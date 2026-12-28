'use strict';
// Shared helpers for skills. Nothing in here knows what vanilla Minecraft "should" produce:
// outcomes are always read back from the server (inventory, windows, entities).

const { Vec3 } = require('vec3');
const SPEC = require('./spec.json');

class SkillError extends Error {
  constructor(status, message, details) {
    super(message);
    if (!SPEC.statuses[status]) throw new Error(`unknown skill status ${status}`);
    this.status = status;
    this.details = details || {};
  }
}

const TRUNK = /_(log|stem)$/;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function withTimeout(promise, ms, makeError) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(makeError()), ms);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

function inventoryCounts(bot) {
  const counts = {};
  for (const item of bot.inventory.items()) counts[item.name] = (counts[item.name] || 0) + item.count;
  const cursor = bot.inventory.selectedItem;
  if (cursor) counts[cursor.name] = (counts[cursor.name] || 0) + cursor.count;
  return counts;
}

function sortedObject(obj) {
  return Object.fromEntries(Object.entries(obj).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)));
}

function inventoryDiff(before, after) {
  const produced = {};
  const consumed = {};
  for (const name of new Set([...Object.keys(before), ...Object.keys(after)])) {
    const delta = (after[name] || 0) - (before[name] || 0);
    if (delta > 0) produced[name] = delta;
    if (delta < 0) consumed[name] = -delta;
  }
  return { produced: sortedObject(produced), consumed: sortedObject(consumed) };
}

// Block ids for a name; 'log' is the one generic alias (any trunk or stem).
function blockIds(mcData, name) {
  if (name === 'log') return mcData.blocksArray.filter((b) => TRUNK.test(b.name)).map((b) => b.id);
  const block = mcData.blocksByName[name];
  return block ? [block.id] : null;
}

function itemId(mcData, name) {
  const item = mcData.itemsByName[name];
  return item ? item.id : null;
}

function owned(bot, name) {
  return bot.inventory.items().filter((i) => i.name === name).reduce((n, i) => n + i.count, 0);
}

function distanceTo(bot, pos) {
  return bot.entity.position.distanceTo(pos);
}

function nearestBlock(bot, ids, maxDistance) {
  const positions = bot.findBlocks({ matching: ids, maxDistance, count: 1 });
  return positions.length ? bot.blockAt(positions[0]) : null;
}

function isLiving(entity, selfId) {
  return entity && entity.id !== selfId && entity.name !== 'item' && entity.type !== 'object'
    && entity.type !== 'orb' && entity.type !== 'projectile' && entity.name !== 'experience_orb';
}

function entitiesNamed(bot, name, maxDistance) {
  return Object.values(bot.entities)
    .filter((e) => isLiving(e, bot.entity.id) && e.name === name && e.position && distanceTo(bot, e.position) <= maxDistance)
    .sort((a, b) => distanceTo(bot, a.position) - distanceTo(bot, b.position));
}

function droppedItem(entity) {
  if (!entity || entity.name !== 'item' || typeof entity.getDroppedItem !== 'function') return null;
  try {
    return entity.getDroppedItem();
  } catch (_) {
    return null;
  }
}

function dropsNear(bot, center, radius, { exclude, name } = {}) {
  return Object.values(bot.entities)
    .filter((e) => e.name === 'item' && e.position && e.position.distanceTo(center) <= radius)
    .filter((e) => !exclude || !exclude.has(e.id))
    .map((e) => ({ entity: e, item: droppedItem(e) }))
    .filter((d) => d.item && (!name || d.item.name === name))
    .sort((a, b) => distanceTo(bot, a.entity.position) - distanceTo(bot, b.entity.position));
}

// Pathfind with a hard deadline; failures become SkillErrors.
async function goto(ctx, goal, timeoutMs, what = 'target') {
  const { bot } = ctx;
  try {
    await withTimeout(bot.pathfinder.goto(goal), timeoutMs || ctx.options.path_timeout_ms,
      () => new SkillError('unreachable', `could not reach the ${what} in time`));
  } catch (e) {
    bot.pathfinder.stop();
    bot.pathfinder.setGoal(null);
    if (e instanceof SkillError) throw e;
    throw new SkillError('unreachable', `could not reach the ${what}: ${e.message}`);
  }
}

async function gotoBlock(ctx, block, what) {
  const { goals } = require('mineflayer-pathfinder');
  if (distanceTo(ctx.bot, block.position.offset(0.5, 0.5, 0.5)) <= 4) return;
  await goto(ctx, new goals.GoalLookAtBlock(block.position, ctx.bot.world, { reach: 4 }), undefined, what || block.name);
}

async function hold(bot, item) {
  if (item && (!bot.heldItem || bot.heldItem.type !== item.type)) await bot.equip(item, 'hand');
}

// Poll `pred` every `step` ticks for up to `ticks` ticks; resolves to the last value.
async function waitUntil(ctx, pred, ticks, step = 2) {
  let value = pred();
  for (let waited = 0; !value && waited < ticks; waited += step) {
    ctx.check();
    await ctx.bot.waitForTicks(step);
    value = pred();
  }
  return value;
}

// Put whatever the cursor holds back into the inventory part of `window`.
async function releaseCursor(bot, window) {
  if (!window.selectedItem) return;
  await bot.putSelectedItemRange(window.inventoryStart, window.inventoryEnd, window, null);
}

// Ask the server for the authoritative contents of a window (also acts as a barrier: every
// packet the server sent earlier has been applied when this resolves).
async function syncWindow(bot, window, ms = 3000) {
  if (typeof bot._syncWindow !== 'function') return;
  try {
    await withTimeout(bot._syncWindow(window), ms, () => new Error('window sync timed out'));
  } catch (_) {
    // A missed sync only loses the barrier; inventory updates still arrive on their own.
  }
}

// Walk to fresh drops near a position and wait for pickup.
async function collectDrops(ctx, center, { radius = 6, settleTicks = 6 } = {}) {
  const { bot } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  await bot.waitForTicks(settleTicks);
  for (let round = 0; round < 3; round++) {
    const drops = dropsNear(bot, center, radius, { exclude: ctx.knownItemEntities });
    if (!drops.length) return;
    for (const { entity } of drops) {
      if (!bot.entities[entity.id]) continue;
      try {
        await goto(ctx, new goals.GoalNear(entity.position.x, entity.position.y, entity.position.z, 0.5), 6000, 'drop');
      } catch (_) {
        continue;
      }
      for (let i = 0; i < 10 && bot.entities[entity.id]; i++) await bot.waitForTicks(2);
    }
  }
}

function vec(x, y, z) {
  return new Vec3(x, y, z);
}

module.exports = {
  SPEC,
  SkillError,
  sleep,
  withTimeout,
  inventoryCounts,
  inventoryDiff,
  sortedObject,
  blockIds,
  itemId,
  owned,
  distanceTo,
  nearestBlock,
  isLiving,
  entitiesNamed,
  droppedItem,
  dropsNear,
  goto,
  gotoBlock,
  hold,
  waitUntil,
  releaseCursor,
  syncWindow,
  collectDrops,
  vec,
};
