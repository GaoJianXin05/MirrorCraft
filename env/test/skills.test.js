'use strict';
// Pure-logic tests for the skill layer (no server needed).

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');

const { SKILLS, SPEC, parseArgs } = require('../src/skills');
const { inventoryDiff, SkillError, blockIds } = require('../src/skills/util');
const { normalizeGrid, fuelCandidates } = require('../src/skills/crafting');
const { ServerTruth, toolOf } = require('../src/skills/truth');
const { mergeOptions, DEFAULT_OPTIONS } = require('../src/body');

const mcData = require('minecraft-data')('1.19');

test('spec and implementations agree', () => {
  assert.deepStrictEqual(Object.keys(SKILLS).sort(), SPEC.skills.map((s) => s.name).sort());
  assert.strictEqual(SPEC.skills.length, 13);
  for (const s of SPEC.skills) assert.strictEqual(typeof SKILLS[s.name].run, 'function');
});

test('parseArgs applies defaults, coerces and rejects', () => {
  assert.deepStrictEqual(parseArgs(SKILLS.mine, { block: 'minecraft:oak_log' }), { block: 'oak_log', count: 1 });
  assert.deepStrictEqual(parseArgs(SKILLS.mine, { block: 'stone', count: '3' }), { block: 'stone', count: 3 });
  assert.deepStrictEqual(parseArgs(SKILLS.smelt, { input: 'raw_iron' }), { input: 'raw_iron', station: 'furnace', count: 1 });
  const bad = [
    [SKILLS.mine, {}],
    [SKILLS.mine, { block: 'stone', count: 5 }],
    [SKILLS.mine, { block: 'Stone Block' }],
    [SKILLS.mine, { block: 'stone', extra: 1 }],
    [SKILLS.smelt, { input: 'raw_iron', station: 'campfire' }],
    [SKILLS.craft_grid, { station: 'inventory', grid: [['a', 'b', 'c', 'd']] }],
    [SKILLS.craft_grid, { station: 'inventory', grid: 'planks' }],
  ];
  for (const [skill, args] of bad) {
    assert.throws(() => parseArgs(skill, args), (e) => e instanceof SkillError && e.status === 'invalid_args');
  }
  const grid = parseArgs(SKILLS.craft_grid, { station: 'crafting_table', grid: [['minecraft:oak_planks', null], [null, 'oak_planks']] });
  assert.deepStrictEqual(grid.grid, [['oak_planks', null], [null, 'oak_planks']]);
});

test('normalizeGrid trims empty rows and enforces the station size', () => {
  const cells = normalizeGrid([['oak_planks', 'oak_planks'], ['oak_planks', 'oak_planks'], [null, null]], 2);
  assert.strictEqual(cells.length, 4);
  assert.deepStrictEqual(cells[3], { x: 1, y: 1, name: 'oak_planks' });
  assert.throws(() => normalizeGrid([['a', 'b', 'c']], 2), (e) => e.status === 'invalid_args');
  assert.throws(() => normalizeGrid([[null, '']], 3), (e) => e.status === 'invalid_args');
});

test('inventoryDiff reports produced and consumed, sorted', () => {
  const diff = inventoryDiff({ oak_log: 3, stick: 2 }, { oak_log: 2, oak_planks: 4, stick: 2 });
  assert.deepStrictEqual(diff, { produced: { oak_planks: 4 }, consumed: { oak_log: 1 } });
});

test('log alias matches every trunk and stem', () => {
  const names = blockIds(mcData, 'log').map((id) => mcData.blocks[id].name);
  assert.ok(names.includes('oak_log') && names.includes('crimson_stem') && names.includes('mangrove_log'));
  assert.ok(!names.includes('oak_planks'));
  assert.strictEqual(blockIds(mcData, 'no_such_block'), null);
});

test('mergeOptions validates names and types', () => {
  assert.strictEqual(mergeOptions({ search_radius: 48 }).search_radius, 48);
  assert.strictEqual(mergeOptions({}).scaffold_blocks[0], DEFAULT_OPTIONS.scaffold_blocks[0]);
  assert.throws(() => mergeOptions({ searchRadius: 1 }), /unknown body option/);
  assert.throws(() => mergeOptions({ search_radius: '1' }), /must be number/);
  assert.throws(() => mergeOptions({ scaffold_blocks: 'dirt' }), /must be array/);
});

function fakeBot(items) {
  const client = new EventEmitter();
  const inventory = { items: () => items };
  return { _client: client, inventory };
}

function item(name, slot = 9) {
  return { name, type: mcData.itemsByName[name].id, slot, count: 1 };
}

function block(name) {
  const b = mcData.blocksByName[name];
  return { name, type: b.id, harvestTools: b.harvestTools, material: b.material };
}

function sendTags(bot, tags) {
  const entries = Object.entries(tags).map(([tagName, names]) => ({
    tagName, entries: names.map((n) => mcData.blocksByName[n].id),
  }));
  bot._client.emit('tags', { tags: [{ tagType: 'minecraft:block', tags: entries }] });
}

test('tool rules follow the server tags, not vanilla tables', () => {
  const pick = item('stone_pickaxe');
  const bot = fakeBot([pick]);
  const truth = new ServerTruth(bot);
  const iron = block('iron_ore');
  const diamond = block('diamond_ore');

  // Without tags: vanilla fallback (stone pickaxe mines iron, not diamond).
  assert.strictEqual(truth.isCorrectTool(pick, iron), true);
  assert.strictEqual(truth.isCorrectTool(pick, diamond), false);

  // A Mirror pack that moves iron_ore to needs_diamond_tool and relaxes diamond_ore.
  sendTags(bot, {
    'minecraft:mineable/pickaxe': ['iron_ore', 'diamond_ore', 'stone'],
    'minecraft:needs_diamond_tool': ['iron_ore'],
    'minecraft:needs_stone_tool': ['diamond_ore'],
  });
  assert.strictEqual(truth.tagsReceived, true);
  assert.strictEqual(truth.isCorrectTool(pick, iron), false);
  assert.strictEqual(truth.isCorrectTool(pick, diamond), true);
  assert.deepStrictEqual(truth.bestTool(iron), { ok: false, item: null });
  assert.strictEqual(truth.bestTool(diamond).item, pick);
  // Blocks without a tool requirement never block mining.
  assert.strictEqual(truth.bestTool(block('dirt')).ok, true);
  assert.deepStrictEqual(toolOf('netherite_axe'), { material: 'netherite', kind: 'axe', tier: 4 });
  assert.strictEqual(toolOf('stick'), null);
});

test('block watch resolves on server updates only', async () => {
  const bot = fakeBot([]);
  const truth = new ServerTruth(bot);
  const pos = { x: 17, y: -3, z: 5 };
  const watch = truth.watch(pos);
  const pending = watch.waitFor((s) => s === 0, 1000);
  bot._client.emit('block_change', { location: pos, type: 1 }); // same block re-sent: ignored
  // multi_block_change record for (x=1, y=13, z=5) in section (1, -1, 0) -> air (state 0)
  const record = (0 << 12) | (1 << 8) | (5 << 4) | 13;
  bot._client.emit('multi_block_change', { chunkCoordinates: { x: 1, y: -1, z: 0 }, records: [record] });
  assert.strictEqual(await pending, 0);
  assert.strictEqual(watch.updates, 2);
  assert.strictEqual(await watch.waitFor((s) => s === 99, 10), null);
  watch.dispose();
});

test('fuel candidates skip the input and non-flammable wood', () => {
  const bot = fakeBot([item('oak_log'), item('crimson_planks'), item('coal'), item('stick')]);
  assert.deepStrictEqual(fuelCandidates(bot, 'oak_log').map((f) => f.name), ['coal', 'stick']);
  assert.deepStrictEqual(fuelCandidates(bot, 'raw_iron').map((f) => f.name), ['coal', 'oak_log', 'stick']);
});
