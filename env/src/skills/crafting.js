'use strict';
// craft_grid, smelt, enchant. None of these consult recipe data: the body submits inputs and
// reads back whatever the server put in the result slot. Mineflayer's own `bot.craft` is not
// used because it predicts the result locally from vanilla recipes.

const {
  SkillError, blockIds, itemId, owned, nearestBlock, gotoBlock, withTimeout, waitUntil,
  releaseCursor, syncWindow,
} = require('./util');

// --- shared ------------------------------------------------------------------------------

async function reachStation(ctx, names) {
  const { bot, mcData } = ctx;
  const ids = names.flatMap((n) => blockIds(mcData, n) || []);
  const block = nearestBlock(bot, ids, ctx.options.station_radius);
  if (!block) {
    throw new SkillError('station_unreachable', `no placed ${names.join('/')} within ${ctx.options.station_radius} blocks`);
  }
  try {
    await gotoBlock(ctx, block, block.name);
  } catch (e) {
    throw new SkillError('station_unreachable', `the ${block.name} could not be reached`);
  }
  return block;
}

async function openStation(ctx, block) {
  try {
    return await withTimeout(ctx.bot.openBlock(block), 5000, () => new Error('no window opened'));
  } catch (e) {
    throw new SkillError('station_unreachable', `could not open the ${block.name}: ${e.message}`);
  }
}

async function takeSlot(bot, window, slot) {
  if (window.slots[slot]) await bot.putAway(slot);
}

// --- craft_grid --------------------------------------------------------------------------

function normalizeGrid(grid, size) {
  const rows = grid.map((row) => row.map((cell) => (cell === null || cell === '' ? null : cell)));
  while (rows.length && rows[rows.length - 1].every((c) => c === null)) rows.pop();
  const width = Math.max(0, ...rows.map((r) => r.length));
  if (rows.length > size || width > size) {
    throw new SkillError('invalid_args', `grid is larger than ${size}x${size} for this station`);
  }
  const cells = [];
  rows.forEach((row, y) => row.forEach((name, x) => { if (name) cells.push({ x, y, name }); }));
  if (!cells.length) throw new SkillError('invalid_args', 'grid is empty');
  return cells;
}

async function placeOne(ctx, window, type, slot) {
  const { bot } = ctx;
  if (!window.selectedItem || window.selectedItem.type !== type) {
    await releaseCursor(bot, window);
    const source = window.findInventoryItem(type, null, false);
    if (!source) throw new SkillError('missing_input', `ran out of ${ctx.mcData.items[type].name}`);
    await bot.clickWindow(source.slot, 0, 0);
  }
  await bot.clickWindow(slot, 1, 0); // right click: one item
}

async function craftGrid(ctx, { station, grid }) {
  const { bot, mcData } = ctx;
  const size = station === 'inventory' ? 2 : 3;
  const cells = normalizeGrid(grid, size);

  const needed = {};
  for (const { name } of cells) {
    if (itemId(mcData, name) === null) throw new SkillError('unknown_id', `unknown item id '${name}'`);
    needed[name] = (needed[name] || 0) + 1;
  }
  const short = Object.entries(needed).filter(([name, n]) => owned(bot, name) < n);
  if (short.length) {
    throw new SkillError('missing_input', `not enough ${short.map(([n]) => n).join(', ')}`,
      { missing: Object.fromEntries(short.map(([n, k]) => [n, k - owned(bot, n)])) });
  }

  let window = bot.inventory;
  if (station === 'crafting_table') {
    const block = await reachStation(ctx, ['crafting_table']);
    window = await openStation(ctx, block);
    if (!window.type.startsWith('minecraft:crafting')) {
      bot.closeWindow(window);
      throw new SkillError('station_unreachable', `unexpected window ${window.type}`);
    }
  }
  const gridSlots = Array.from({ length: size * size }, (_, i) => i + 1);
  let result = null;
  try {
    for (const slot of gridSlots) await takeSlot(bot, window, slot); // leftovers from before
    for (const { x, y, name } of cells) {
      ctx.check();
      await placeOne(ctx, window, itemId(mcData, name), 1 + x + size * y);
    }
    await releaseCursor(bot, window);
    await syncWindow(bot, window);
    result = window.slots[0];
    if (result) await bot.putAway(0);
  } finally {
    await releaseCursor(bot, window).catch(() => {});
    for (const slot of gridSlots) await takeSlot(bot, window, slot).catch(() => {});
    if (window !== bot.inventory) bot.closeWindow(window);
  }
  if (!result) {
    throw new SkillError('no_result', 'the server produced nothing for this grid');
  }
  return { message: `crafted ${result.count} ${result.name}`, details: { station } };
}

// --- smelt -------------------------------------------------------------------------------

// Fuel candidates in order of preference, with a rough items-per-fuel estimate used only to
// decide how much to insert. Whether an item is fuel is the server's decision: the fuel slot
// rejects anything else, and rejected candidates are skipped.
const FUELS = [
  [/^coal_block$/, 80], [/^lava_bucket$/, 100], [/^dried_kelp_block$/, 20], [/^blaze_rod$/, 12],
  [/^(coal|charcoal)$/, 8], [/_planks$/, 1.5], [/_(log|wood)$/, 1.5], [/^stick$/, 0.5],
  [/_sapling$/, 0.5], [/^bamboo$/, 0.25],
];
const NOT_FUEL = /^(crimson|warped)_/;

function fuelCandidates(bot, input) {
  const out = [];
  for (const [pattern, perFuel] of FUELS) {
    for (const item of bot.inventory.items()) {
      if (item.name === input || NOT_FUEL.test(item.name) || !pattern.test(item.name)) continue;
      if (!out.some((c) => c.type === item.type)) out.push({ type: item.type, name: item.name, perFuel });
    }
  }
  return out;
}

async function insertFuel(ctx, furnace, input, items) {
  const { bot } = ctx;
  for (const fuel of fuelCandidates(bot, input)) {
    const want = Math.min(owned(bot, fuel.name), Math.max(1, Math.ceil(items / fuel.perFuel)));
    try {
      await furnace.putFuel(fuel.type, null, want);
    } catch (_) {
      await releaseCursor(bot, furnace).catch(() => {});
    }
    await syncWindow(bot, furnace);
    if (furnace.fuelItem() && furnace.fuelItem().type === fuel.type) return fuel.name;
  }
  return null;
}

async function smelt(ctx, { input, station, count }) {
  const { bot, mcData } = ctx;
  const inputType = itemId(mcData, input);
  if (inputType === null) throw new SkillError('unknown_id', `unknown item id '${input}'`);
  if (owned(bot, input) < count) {
    throw new SkillError('missing_input', `you own ${owned(bot, input)} ${input}, not ${count}`);
  }
  const block = await reachStation(ctx, [station]);
  let furnace;
  try {
    furnace = await withTimeout(bot.openFurnace(block), 5000, () => new Error('no window opened'));
  } catch (e) {
    throw new SkillError('station_unreachable', `could not open the ${station}: ${e.message}`);
  }

  const details = { station };
  try {
    await syncWindow(bot, furnace);
    if (furnace.outputItem()) await furnace.takeOutput(); // leftovers count as produced
    if (furnace.inputItem()) await furnace.takeInput();
    await furnace.putInput(inputType, null, count);
    await syncWindow(bot, furnace);
    if (!furnace.inputItem() || furnace.inputItem().type !== inputType) {
      throw new SkillError('blocked', `the ${station} did not accept ${input}`);
    }

    const burning = () => (furnace.fuel || 0) > 0;
    if (!furnace.fuelItem() && !burning()) {
      const fuel = await insertFuel(ctx, furnace, input, count);
      if (!fuel) throw new SkillError('no_fuel', 'you own nothing the station accepts as fuel');
      details.fuel = fuel;
    }

    // Cooking progress only starts when the server has a recipe for the input in this
    // station (a station still lit from an earlier job proves nothing).
    const outCount = () => (furnace.outputItem() ? furnace.outputItem().count : 0);
    const started = await waitUntil(ctx, () => (furnace.progress || 0) > 0 || outCount() > 0,
      ctx.options.smelt_start_ticks, 5);
    if (!started) throw new SkillError('no_result', `the ${station} did not start processing ${input}`);

    let refueled = false;
    let lastSignal = `${furnace.progress}/${outCount()}/${furnace.inputItem() && furnace.inputItem().count}`;
    let idleTicks = 0;
    const deadline = Date.now() + ctx.options.smelt_timeout_ms;
    while (Date.now() < deadline) {
      ctx.check();
      const left = furnace.inputItem();
      const out = furnace.outputItem();
      if (!left || left.type !== inputType) break;
      if (out && out.count >= out.stackSize) break;
      if (!burning() && !furnace.fuelItem()) {
        if (refueled || !(await insertFuel(ctx, furnace, input, left.count))) break;
        refueled = true;
      }
      await bot.waitForTicks(10);
      const signal = `${furnace.progress}/${outCount()}/${furnace.inputItem() && furnace.inputItem().count}`;
      idleTicks = signal === lastSignal ? idleTicks + 10 : 0;
      lastSignal = signal;
      if (idleTicks >= ctx.options.smelt_start_ticks * 2) break; // stalled
    }
  } finally {
    await syncWindow(bot, furnace);
    if (furnace.outputItem()) await furnace.takeOutput().catch(() => {});
    if (furnace.inputItem()) await furnace.takeInput().catch(() => {});
    if (furnace.fuelItem()) await furnace.takeFuel().catch(() => {});
    furnace.close();
  }
  return { message: `processed ${input} in the ${station}`, details };
}

// --- enchant -----------------------------------------------------------------------------

async function enchant(ctx, { item, option }) {
  const { bot, mcData } = ctx;
  const type = itemId(mcData, item);
  if (type === null) throw new SkillError('unknown_id', `unknown item id '${item}'`);
  if (!owned(bot, item)) throw new SkillError('missing_input', `you do not own ${item}`);
  if (!owned(bot, 'lapis_lazuli')) throw new SkillError('missing_input', 'enchanting needs lapis_lazuli');
  if (bot.experience.level < 1) throw new SkillError('missing_input', 'enchanting needs experience levels');

  const block = await reachStation(ctx, ['enchanting_table']);
  let table;
  try {
    table = await withTimeout(bot.openEnchantmentTable(block), 5000, () => new Error('no window opened'));
  } catch (e) {
    throw new SkillError('station_unreachable', `could not open the enchanting_table: ${e.message}`);
  }
  let details = {};
  try {
    await placeOne(ctx, table, type, 0);
    await releaseCursor(bot, table);
    const lapis = table.findInventoryItem(itemId(mcData, 'lapis_lazuli'), null, false);
    await bot.moveSlotItem(lapis.slot, 1);
    await syncWindow(bot, table);

    const offered = await waitUntil(ctx, () => table.enchantments.some((e) => e.level > 0),
      ctx.options.enchant_wait_ticks, 2);
    if (!offered) throw new SkillError('no_result', `the table offered no enchantment for ${item}`);

    const lapisCount = table.slots[1] ? table.slots[1].count : 0;
    const usable = table.enchantments
      .map((e, i) => ({ i, level: e.level }))
      .filter((e) => e.level > 0 && e.level <= bot.experience.level && lapisCount >= e.i + 1);
    if (!usable.length) {
      throw new SkillError('missing_input', 'not enough experience levels or lapis_lazuli for any offer',
        { levels: table.enchantments.map((e) => e.level), lapis: lapisCount });
    }
    const pick = option === 'highest' ? usable[usable.length - 1]
      : option === 'middle' ? usable[Math.floor((usable.length - 1) / 2)] : usable[0];
    await withTimeout(table.enchant(pick.i), 5000, () => new SkillError('no_result', 'the table did not respond'));
    await syncWindow(bot, table);
    let enchants = [];
    try {
      enchants = (table.slots[0] && table.slots[0].enchants) || [];
    } catch (_) { /* unreadable NBT */ }
    details = { option, slot: pick.i, level_required: pick.level, enchantments: enchants.map((e) => ({ id: e.name, level: e.lvl })) };
  } finally {
    if (table.slots[0]) await bot.putAway(0).catch(() => {});
    if (table.slots[1]) await bot.putAway(1).catch(() => {});
    table.close();
  }
  return { message: `enchanted ${item}`, details };
}

module.exports = { craftGrid, smelt, enchant, normalizeGrid, fuelCandidates };
