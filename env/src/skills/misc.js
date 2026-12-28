'use strict';
// place, equip, trade, wait.

const {
  SkillError, itemId, owned, distanceTo, entitiesNamed, goto, hold, withTimeout, vec,
} = require('./util');

const AIR = new Set(['air', 'cave_air', 'void_air']);

function overlapsBot(bot, p) {
  const e = bot.entity.position;
  const half = 0.3;
  return p.x < e.x + half && p.x + 1 > e.x - half
    && p.z < e.z + half && p.z + 1 > e.z - half
    && p.y < e.y + 1.8 && p.y + 1 > e.y;
}

// Free spots on top of a solid block near the bot, nearest first (preferring the bot's level).
function placeSpots(bot) {
  const base = bot.entity.position.floored();
  const spots = [];
  for (let dy = -1; dy <= 1; dy += 1) {
    for (let dx = -3; dx <= 3; dx += 1) {
      for (let dz = -3; dz <= 3; dz += 1) {
        const p = base.offset(dx, dy, dz);
        const at = bot.blockAt(p);
        const below = bot.blockAt(p.offset(0, -1, 0));
        if (!at || !below || !AIR.has(at.name) || below.boundingBox !== 'block') continue;
        if (overlapsBot(bot, p)) continue;
        const d = distanceTo(bot, p.offset(0.5, 0.5, 0.5));
        if (d < 1.5 || d > 4) continue;
        spots.push({ p, below, score: Math.abs(dy) * 2 + Math.abs(d - 2.2) });
      }
    }
  }
  return spots.sort((a, b) => a.score - b.score);
}

async function place(ctx, { block }) {
  const { bot, mcData } = ctx;
  if (!mcData.blocksByName[block] || itemId(mcData, block) === null) {
    throw new SkillError('unknown_id', `unknown placeable block id '${block}'`);
  }
  const item = bot.inventory.items().find((i) => i.name === block);
  if (!item) throw new SkillError('missing_input', `you do not own ${block}`);
  const spots = placeSpots(bot);
  if (!spots.length) throw new SkillError('blocked', 'no free spot to place a block here');
  await hold(bot, item);
  let lastError = null;
  for (const { p, below } of spots.slice(0, 4)) {
    ctx.check();
    try {
      await bot.lookAt(p.offset(0.5, 0, 0.5), true);
      await bot.placeBlock(below, vec(0, 1, 0));
    } catch (e) {
      lastError = e;
    }
    const now = bot.blockAt(p);
    if (now && now.name === block) {
      return { message: `placed ${block}`, details: { position: { x: p.x, y: p.y, z: p.z } } };
    }
  }
  throw new SkillError('blocked', `could not place ${block}${lastError ? `: ${lastError.message}` : ''}`);
}

async function equip(ctx, { item }) {
  const { bot, mcData } = ctx;
  if (itemId(mcData, item) === null) throw new SkillError('unknown_id', `unknown item id '${item}'`);
  const owned_ = bot.inventory.items().find((i) => i.name === item);
  if (!owned_) throw new SkillError('missing_input', `you do not own ${item}`);
  await bot.equip(owned_, 'hand');
  return { message: `holding ${item}`, details: {} };
}

async function trade(ctx, { with: partner, give, get, count }) {
  const { bot, mcData } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  for (const name of [give, get]) {
    if (itemId(mcData, name) === null) throw new SkillError('unknown_id', `unknown item id '${name}'`);
  }
  if (!owned(bot, give)) throw new SkillError('missing_input', `you do not own ${give}`);
  const villager = entitiesNamed(bot, partner, ctx.options.search_radius)[0];
  if (!villager) throw new SkillError('no_target', `no ${partner} within ${ctx.options.search_radius} blocks`);
  await goto(ctx, new goals.GoalFollow(villager, 2), undefined, partner);

  let window;
  try {
    window = await withTimeout(bot.openVillager(villager), 5000, () => new Error('no trade window opened'));
  } catch (e) {
    throw new SkillError('unreachable', `could not trade with the ${partner}: ${e.message}`);
  }
  try {
    const name = (it) => (it ? mcData.items[it.type] && mcData.items[it.type].name : null);
    const index = (window.trades || []).findIndex((t) => name(t.outputItem) === get
      && (name(t.inputItem1) === give || (t.hasItem2 && name(t.inputItem2) === give)));
    // Only the requested offer is checked; other offers are never reported.
    if (index < 0) throw new SkillError('no_result', `the ${partner} did not accept ${give} for ${get}`);
    const offer = window.trades[index];
    const left = offer.maximumNbTradeUses - offer.nbTradeUses;
    if (offer.tradeDisabled || left <= 0) throw new SkillError('no_result', 'that offer is currently unavailable');
    const price1 = offer.realPrice !== undefined ? offer.realPrice : offer.inputItem1.count;
    const times = Math.min(count, left);
    const short = [];
    if (owned(bot, name(offer.inputItem1)) < price1 * times) short.push(name(offer.inputItem1));
    if (offer.hasItem2 && owned(bot, name(offer.inputItem2)) < offer.inputItem2.count * times) short.push(name(offer.inputItem2));
    if (short.length) throw new SkillError('missing_input', `not enough ${short.join(', ')} for this offer`);
    await bot.trade(window, index, times);
    return { message: `traded ${times} time(s)`, details: { times } };
  } finally {
    window.close();
  }
}

async function wait(ctx, { ticks }) {
  await ctx.bot.waitForTicks(ticks);
  return { message: `waited ${ticks} ticks`, details: {} };
}

module.exports = { place, equip, trade, wait, placeSpots };
