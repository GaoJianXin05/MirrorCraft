'use strict';
// explore, prepare_access, ascend, collect.

const {
  SkillError, blockIds, itemId, owned, distanceTo, nearestBlock, entitiesNamed, dropsNear, goto,
  gotoBlock, vec,
} = require('./util');

// Four horizontal headings: east, south, west, north.
const HEADINGS = [[1, 0], [0, 1], [-1, 0], [0, -1]];

function resolveTarget(mcData, target) {
  const blocks = blockIds(mcData, target);
  if (blocks) return { kind: 'block', ids: blocks };
  if (target !== 'player' && mcData.entitiesByName[target]) return { kind: 'entity' };
  return null;
}

function locate(ctx, target, spec) {
  const { bot } = ctx;
  if (spec.kind === 'block') {
    const block = nearestBlock(bot, spec.ids, ctx.options.search_radius);
    return block ? { position: block.position, block } : null;
  }
  const entity = entitiesNamed(bot, target, ctx.options.search_radius)[0];
  return entity ? { position: entity.position, entity } : null;
}

async function approach(ctx, found) {
  const { goals } = require('mineflayer-pathfinder');
  if (found.block) {
    await gotoBlock(ctx, found.block);
  } else {
    await goto(ctx, new goals.GoalFollow(found.entity, 2), undefined, found.entity.name);
  }
}

function cellOf(pos, size) {
  return [Math.floor(pos.x / size), Math.floor(pos.y / size), Math.floor(pos.z / size)];
}

// One leg of exploration: walk to the centre of the next unvisited cell along the current
// heading, turning when a cell is visited or unreachable. Block targets also descend a band
// after `descend_after` fruitless legs at the current depth (no assumptions about where any
// block "should" be; the world decides).
async function exploreLeg(ctx, spec, state, remainingMs) {
  const { bot } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  const size = ctx.options.explore_cell;
  const here = bot.entity.position;
  const [cx, cy, cz] = cellOf(here, size);
  const minY = (bot.game && bot.game.minY !== undefined ? bot.game.minY : -64) + 8;

  if (spec.kind === 'block' && state.fruitless >= ctx.options.explore_descend_after && here.y - size > minY) {
    const [dx, dz] = HEADINGS[state.heading];
    const goal = new goals.GoalNear(here.x + dx * 4, here.y - size, here.z + dz * 4, 2);
    state.fruitless = 0;
    await goto(ctx, goal, Math.min(remainingMs, ctx.options.path_timeout_ms * 2), 'lower level');
    return 'descend';
  }

  for (let turn = 0; turn < 4; turn += 1) {
    const heading = (state.heading + [0, 1, 3, 2][turn]) % 4;
    const [dx, dz] = HEADINGS[heading];
    const key = `${cx + dx},${cy},${cz + dz}`;
    if (state.visited.has(key)) continue;
    state.heading = heading;
    const tx = (cx + dx) * size + size / 2;
    const tz = (cz + dz) * size + size / 2;
    try {
      await goto(ctx, new goals.GoalNearXZ(tx, tz, 3), Math.min(remainingMs, ctx.options.path_timeout_ms), 'next region');
      state.visited.add(key);
      state.fruitless += 1;
      return 'moved';
    } catch (e) {
      state.visited.add(key); // do not retry an unreachable cell
    }
  }
  // Every neighbour is visited: keep going straight, two cells out.
  const [dx, dz] = HEADINGS[state.heading];
  await goto(ctx, new goals.GoalNearXZ(here.x + dx * size * 2, here.z + dz * size * 2, 3),
    Math.min(remainingMs, ctx.options.path_timeout_ms), 'next region');
  state.fruitless += 1;
  return 'moved';
}

async function explore(ctx, { target }) {
  const { bot, mcData } = ctx;
  const spec = resolveTarget(mcData, target);
  if (!spec) throw new SkillError('unknown_id', `unknown block or entity id '${target}'`);
  const state = ctx.state.explore || (ctx.state.explore = {
    heading: ctx.options.explore_heading % 4, visited: new Set(), fruitless: 0,
  });
  state.visited.add(cellOf(bot.entity.position, ctx.options.explore_cell).join(','));

  const start = bot.entity.position.clone();
  const deadline = Date.now() + ctx.options.explore_ms;
  let legs = 0;
  let found = locate(ctx, target, spec);
  while (!found && Date.now() < deadline) {
    ctx.check();
    try {
      await exploreLeg(ctx, spec, state, deadline - Date.now());
    } catch (e) {
      state.heading = (state.heading + 1) % 4;
    }
    legs += 1;
    found = locate(ctx, target, spec);
  }
  const travelled = Math.round(distanceTo(bot, start));
  if (!found) {
    throw new SkillError('no_target', `no ${target} found after exploring`, { legs, travelled });
  }
  state.fruitless = 0;
  try {
    await approach(ctx, found);
  } catch (e) {
    throw new SkillError('unreachable', `found ${target} but could not get close`,
      { legs, travelled, distance: Math.round(distanceTo(bot, found.position)) });
  }
  return {
    message: `found ${target}`,
    details: { legs, travelled, distance: Math.round(distanceTo(bot, found.position)) },
  };
}

// --- prepare_access ----------------------------------------------------------------------

function ownedScaffold(ctx, names) {
  const { bot, mcData } = ctx;
  return names.filter((n) => owned(bot, n) > 0).map((n) => itemId(mcData, n)).filter((id) => id !== null);
}

async function withMovements(ctx, tweak, fn) {
  const { bot } = ctx;
  const original = bot.pathfinder.movements;
  const { Movements } = require('mineflayer-pathfinder');
  const moves = new Movements(bot, ctx.mcData);
  Object.assign(moves, ctx.baseMovementSettings);
  moves.blocksCantBreak = new Set(original.blocksCantBreak);
  moves.scafoldingBlocks = original.scafoldingBlocks.slice();
  tweak(moves);
  bot.pathfinder.setMovements(moves);
  try {
    return await fn();
  } finally {
    bot.pathfinder.setMovements(original);
  }
}

async function prepareAccess(ctx, { target }) {
  const { bot, mcData } = ctx;
  const ids = blockIds(mcData, target);
  if (!ids) throw new SkillError('unknown_id', `unknown block id '${target}'`);
  const block = nearestBlock(bot, ids, ctx.options.search_radius);
  if (!block) throw new SkillError('no_target', `no ${target} within ${ctx.options.search_radius} blocks`);
  const center = block.position.offset(0.5, 0.5, 0.5);
  if (distanceTo(bot, center) <= 4) {
    return { message: `${target} is already within reach`, details: { distance: Math.round(distanceTo(bot, center)) } };
  }
  try {
    await gotoBlock(ctx, block);
    return { message: `${target} is now within reach`, details: { method: 'path' } };
  } catch (_) {
    // Retry with every owned pillar block as scaffolding and a longer deadline.
  }
  const scaffold = ownedScaffold(ctx, ctx.options.pillar_blocks);
  const { goals } = require('mineflayer-pathfinder');
  await withMovements(ctx, (m) => {
    m.scafoldingBlocks = [...new Set([...m.scafoldingBlocks, ...scaffold])];
    m.allow1by1towers = true;
    m.canDig = true;
  }, () => goto(ctx, new goals.GoalLookAtBlock(block.position, bot.world, { reach: 4 }),
    ctx.options.path_timeout_ms * 2, target));
  return { message: `${target} is now within reach`, details: { method: 'scaffold' } };
}

// --- ascend ------------------------------------------------------------------------------

function isSolid(block) {
  return !!block && block.boundingBox === 'block';
}

function coverAbove(bot, pos, limit) {
  for (let y = pos.y + 2; y <= Math.min(pos.y + limit, 319); y += 1) {
    if (isSolid(bot.blockAt(vec(pos.x, y, pos.z)))) return y;
  }
  return null;
}

async function ascend(ctx, { height }) {
  const { bot } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  const feet = bot.entity.position.floored();
  const scaffold = ownedScaffold(ctx, ctx.options.pillar_blocks);

  if (height > 0) {
    const blocks = ctx.options.pillar_blocks.reduce((n, name) => n + owned(bot, name), 0);
    if (blocks < height) {
      throw new SkillError('missing_input', `pillaring ${height} needs ${height} of ${ctx.options.pillar_blocks.join('/')}`);
    }
    await withMovements(ctx, (m) => {
      m.scafoldingBlocks = scaffold;
      m.allow1by1towers = true;
    }, () => goto(ctx, new goals.GoalBlock(feet.x, feet.y + height, feet.z), ctx.options.path_timeout_ms, 'pillar top'));
    return { message: `climbed ${Math.round(bot.entity.position.y - feet.y)} blocks`, details: { y: Math.floor(bot.entity.position.y) } };
  }

  if (coverAbove(bot, feet, 320) === null) {
    return { message: 'already under open sky', details: { y: feet.y } };
  }
  // Highest solid block in this column that the client knows about.
  let top = feet.y;
  for (let y = 319; y > feet.y; y -= 1) {
    if (isSolid(bot.blockAt(vec(feet.x, y, feet.z)))) {
      top = y;
      break;
    }
  }
  await withMovements(ctx, (m) => {
    m.scafoldingBlocks = [...new Set([...m.scafoldingBlocks, ...scaffold])];
    m.allow1by1towers = true;
    m.canDig = true;
  }, () => goto(ctx, new goals.GoalY(top + 1), ctx.options.path_timeout_ms * 3, 'surface'));
  const now = bot.entity.position.floored();
  return { message: `returned to the surface at y=${now.y}`, details: { y: now.y, open_sky: coverAbove(bot, now, 320) === null } };
}

// --- collect -----------------------------------------------------------------------------

async function collect(ctx, { item }) {
  const { bot, mcData } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  if (itemId(mcData, item) === null) throw new SkillError('unknown_id', `unknown item id '${item}'`);
  const drops = dropsNear(bot, bot.entity.position, ctx.options.collect_radius, { name: item });
  if (!drops.length) throw new SkillError('no_target', `no dropped ${item} within ${ctx.options.collect_radius} blocks`);
  let reached = 0;
  for (const { entity } of drops.slice(0, 4)) {
    ctx.check();
    if (!bot.entities[entity.id]) continue;
    try {
      const p = entity.position;
      await goto(ctx, new goals.GoalNear(p.x, p.y, p.z, 0.5), undefined, `dropped ${item}`);
      reached += 1;
    } catch (_) {
      continue;
    }
    for (let i = 0; i < 10 && bot.entities[entity.id]; i += 1) await bot.waitForTicks(2);
  }
  if (!reached) throw new SkillError('unreachable', `could not reach the dropped ${item}`);
  return { message: `walked over ${reached} dropped ${item}`, details: { drops: drops.length } };
}

module.exports = { explore, prepareAccess, ascend, collect, resolveTarget };
