'use strict';
// mine, attack: break blocks / defeat entities and pick up whatever the server dropped.

const {
  SkillError, blockIds, distanceTo, entitiesNamed, goto, gotoBlock, hold, collectDrops,
} = require('./util');
const { toolOf, posKey } = require('./truth');

// Break one block and wait until the *server* reports it gone. Mineflayer's own dig timer
// uses vanilla speeds and marks the block air locally; a Mirror tag change can make the real
// break slower (the server then finishes it later) or impossible within the time limit.
async function digConfirmed(ctx, block) {
  const { bot } = ctx;
  const watch = ctx.truth.watch(block.position);
  const original = block.stateId;
  try {
    const estimate = bot.digTime(block);
    await bot.dig(block, true);
    const limit = Math.min(ctx.options.dig_timeout_ms, Math.max(4000, estimate * 4 + 2000));
    const state = await watch.waitFor((s) => s !== original, limit);
    if (state === null) {
      // The server never changed the block: undo Mineflayer's local guess.
      bot._updateBlockState(block.position, original);
      return false;
    }
    return true;
  } catch (e) {
    if (bot.targetDigBlock) bot.stopDigging();
    throw new SkillError('blocked', `could not break ${block.name}: ${e.message}`);
  } finally {
    watch.dispose();
  }
}

async function mine(ctx, { block, count }) {
  const { bot, mcData } = ctx;
  const ids = blockIds(mcData, block);
  if (!ids) throw new SkillError('unknown_id', `unknown block id '${block}'`);

  const tried = new Set();
  const broken = [];
  let lastError = null;
  let failures = 0;
  while (broken.length < count && failures < 3) {
    ctx.check();
    const found = bot.findBlocks({ matching: ids, maxDistance: ctx.options.search_radius, count: 32 })
      .filter((p) => !tried.has(posKey(p)));
    if (!found.length) break;
    const target = bot.blockAt(found[0]);
    tried.add(posKey(found[0]));
    if (!target) continue;

    const tool = ctx.truth.bestTool(target);
    if (!tool.ok) {
      lastError = new SkillError('needs_tool', `${target.name} needs a tool you do not own`);
      break;
    }
    try {
      await gotoBlock(ctx, target);
    } catch (e) {
      lastError = e;
      failures += 1;
      continue;
    }
    const fresh = bot.blockAt(target.position);
    if (!fresh || !ids.includes(fresh.type)) continue;
    await hold(bot, ctx.truth.bestTool(fresh).item);
    if (await digConfirmed(ctx, fresh)) {
      broken.push(fresh.position.clone());
      await collectDrops(ctx, fresh.position.offset(0.5, 0.5, 0.5), { radius: ctx.options.drop_radius });
    } else {
      lastError = new SkillError('blocked', `${fresh.name} did not break in time`);
      failures += 1;
    }
  }

  if (!broken.length) {
    throw lastError || new SkillError('no_target', `no ${block} within ${ctx.options.search_radius} blocks`);
  }
  return {
    message: `broke ${broken.length} of ${count} ${block}`,
    details: { requested: count, broken: broken.length },
  };
}

// Strongest owned melee weapon: swords first, then axes, by tier. Damage values are
// hard-coded in the game, so preferring by tier leaks no rule information.
function bestWeapon(bot) {
  let best = null;
  let score = -1;
  for (const item of bot.inventory.items()) {
    const tool = toolOf(item.name);
    if (!tool || (tool.kind !== 'sword' && tool.kind !== 'axe')) continue;
    const s = (tool.kind === 'sword' ? 10 : 0) + tool.tier;
    if (s > score) {
      score = s;
      best = item;
    }
  }
  return best;
}

async function fight(ctx, entity) {
  const { bot } = ctx;
  const { goals } = require('mineflayer-pathfinder');
  let dead = false;
  const onDead = (e) => { if (e.id === entity.id) dead = true; };
  bot.on('entityDead', onDead);
  const deadline = Date.now() + ctx.options.fight_timeout_ms;
  let last = entity.position.clone();
  try {
    bot.pathfinder.setGoal(new goals.GoalFollow(entity, 2), true);
    while (!dead && bot.entities[entity.id] && Date.now() < deadline) {
      ctx.check();
      last = entity.position.clone();
      if (distanceTo(bot, entity.position) <= 3.2) {
        await bot.lookAt(entity.position.offset(0, entity.height * 0.8, 0), true);
        bot.attack(entity);
        await bot.waitForTicks(ctx.options.attack_interval_ticks);
      } else {
        await bot.waitForTicks(4);
      }
    }
  } finally {
    bot.removeListener('entityDead', onDead);
    bot.pathfinder.setGoal(null);
  }
  if (!dead && !bot.entities[entity.id]) {
    // Gone without a death event (despawned or out of tracking range).
    return { dead: false, position: last };
  }
  return { dead, position: last };
}

async function attack(ctx, { target, count }) {
  const { bot, mcData } = ctx;
  if (target === 'player') throw new SkillError('invalid_args', 'players are not valid targets');
  if (!mcData.entitiesByName[target]) throw new SkillError('unknown_id', `unknown entity id '${target}'`);

  await hold(bot, bestWeapon(bot));
  const kills = [];
  let lastError = null;
  const tried = new Set();
  while (kills.length < count) {
    ctx.check();
    const entity = entitiesNamed(bot, target, ctx.options.search_radius).find((e) => !tried.has(e.id));
    if (!entity) break;
    tried.add(entity.id);
    const outcome = await fight(ctx, entity);
    if (outcome.dead) {
      kills.push(outcome.position);
    } else {
      lastError = new SkillError('unreachable', `could not defeat the ${target} in time`);
      if (tried.size >= count + 2) break;
    }
  }
  for (const pos of kills) await collectDrops(ctx, pos, { radius: ctx.options.drop_radius, settleTicks: 10 });

  if (!kills.length) {
    throw lastError || new SkillError('no_target', `no ${target} within ${ctx.options.search_radius} blocks`);
  }
  return { message: `defeated ${kills.length} of ${count} ${target}`, details: { requested: count, defeated: kills.length } };
}

module.exports = { mine, attack, digConfirmed };
