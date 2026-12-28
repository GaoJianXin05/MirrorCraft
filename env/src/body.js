'use strict';
// The agent's body: one Mineflayer bot on a managed server.
//
// Every action is reported by what the server actually did: the result carries the
// inventory difference measured before and after the action (after a server round trip), so
// a Mirror rule shows up as an unexpected `produced`/`consumed`, never as a vanilla guess.
//
// Mineflayer is required lazily so `ping` works before `npm install`.

const { RpcError } = require('./rpc');

const NOT_CONNECTED = -32010;
const CONNECT_FAILED = -32011;
const BAD_OPTIONS = -32012;

const DEFAULT_OPTIONS = Object.freeze({
  search_radius: 32, // mine/attack/explore/trade: how far to look for targets
  station_radius: 16, // craft_grid/smelt/enchant: how far a placed station may be
  drop_radius: 8, // mine/attack: radius around the broken block / dead mob for drops
  collect_radius: 16,
  observe_radius: 16,
  observe_blocks: ['log', 'crafting_table', 'furnace'],
  observe_entities: 10,
  path_timeout_ms: 20000,
  dig_timeout_ms: 30000,
  fight_timeout_ms: 20000,
  attack_interval_ticks: 12,
  smelt_start_ticks: 40,
  smelt_timeout_ms: 90000,
  enchant_wait_ticks: 20,
  explore_ms: 30000,
  explore_cell: 16,
  explore_descend_after: 2,
  explore_heading: 0,
  action_timeout_ms: 180000,
  scaffold_blocks: ['dirt'], // what the pathfinder may place while walking
  pillar_blocks: ['dirt', 'cobblestone', 'cobbled_deepslate', 'netherrack'], // ascend/prepare_access
  protect_blocks: ['crafting_table', 'furnace', 'blast_furnace', 'smoker', 'enchanting_table', 'chest'],
  allow_parkour: false,
  allow_sprinting: true,
});

function mineflayerAvailable() {
  try {
    require.resolve('mineflayer');
    require.resolve('mineflayer-pathfinder');
    require.resolve('minecraft-data');
    return true;
  } catch (_) {
    return false;
  }
}

function mergeOptions(given) {
  const options = { ...DEFAULT_OPTIONS };
  for (const [key, value] of Object.entries(given || {})) {
    if (!(key in DEFAULT_OPTIONS)) throw new RpcError(BAD_OPTIONS, `unknown body option '${key}'`);
    const expected = Array.isArray(DEFAULT_OPTIONS[key]) ? 'array' : typeof DEFAULT_OPTIONS[key];
    const actual = Array.isArray(value) ? 'array' : typeof value;
    if (expected !== actual) throw new RpcError(BAD_OPTIONS, `body option '${key}' must be ${expected}`);
    options[key] = value;
  }
  return options;
}

function round1(v) {
  return Math.round(v * 10) / 10;
}

class Body {
  constructor({ onEvent = () => {} } = {}) {
    this.onEvent = onEvent;
    this.bot = null;
    this.mcData = null;
    this.truth = null;
    this.options = { ...DEFAULT_OPTIONS };
    this.state = {};
    this.queue = Promise.resolve();
    this.actions = 0;
  }

  available() {
    return mineflayerAvailable();
  }

  _requireBot() {
    if (!this.bot) throw new RpcError(NOT_CONNECTED, 'body is not connected to a server');
    return this.bot;
  }

  async connect({ host = '127.0.0.1', port, username = 'MirrorBot', version, timeoutMs = 60000, options } = {}) {
    if (this.bot) throw new RpcError(CONNECT_FAILED, 'body is already connected');
    if (!Number.isInteger(port)) throw new RpcError(-32602, 'connect: integer "port" is required');
    const merged = mergeOptions(options);
    if (!mineflayerAvailable()) {
      throw new RpcError(CONNECT_FAILED, 'mineflayer is not installed; run `npm install` in env/');
    }
    const mineflayer = require('mineflayer');
    const { pathfinder } = require('mineflayer-pathfinder');
    const { ServerTruth } = require('./skills/truth');

    const createOptions = { host, port, username, auth: 'offline', hideErrors: true };
    if (version) createOptions.version = version;
    const bot = mineflayer.createBot(createOptions);
    bot.loadPlugin(pathfinder);
    const truth = new ServerTruth(bot); // before spawn: tags arrive during login

    try {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(`spawn timeout after ${timeoutMs} ms`)), timeoutMs);
        const done = (fn) => (arg) => {
          clearTimeout(timer);
          fn(arg);
        };
        bot.once('spawn', done(resolve));
        bot.once('error', done(reject));
        bot.once('kicked', done((reason) => reject(new Error(`kicked: ${JSON.stringify(reason)}`))));
        bot.once('end', done((reason) => reject(new Error(`connection ended: ${reason}`))));
      });
    } catch (e) {
      try { bot.quit(); } catch (_) { /* ignore */ }
      throw new RpcError(CONNECT_FAILED, e.message);
    }

    this.bot = bot;
    this.truth = truth;
    this.options = merged;
    this.state = {};
    this.mcData = require('minecraft-data')(bot.version);
    bot.pathfinder.setMovements(this._movements());
    bot.on('kicked', (reason) => this.onEvent('kicked', { reason: JSON.stringify(reason) }));
    bot.on('end', (reason) => {
      this.bot = null;
      this.onEvent('disconnected', { reason: String(reason) });
    });
    bot.on('death', () => this.onEvent('death', {}));
    await bot.waitForChunksToLoad().catch(() => {});
    return { username: bot.username, version: bot.version, tags: truth.tagsReceived, options: this.options };
  }

  _movementSettings() {
    return { allowParkour: this.options.allow_parkour, allowSprinting: this.options.allow_sprinting, canOpenDoors: false };
  }

  _movements() {
    const { Movements } = require('mineflayer-pathfinder');
    const moves = new Movements(this.bot, this.mcData);
    Object.assign(moves, this._movementSettings());
    moves.scafoldingBlocks = this.options.scaffold_blocks
      .map((n) => this.mcData.itemsByName[n]).filter(Boolean).map((i) => i.id);
    for (const name of this.options.protect_blocks) {
      const block = this.mcData.blocksByName[name];
      if (block) moves.blocksCantBreak.add(block.id);
    }
    return moves;
  }

  // --- reading ---------------------------------------------------------------------------

  inventory() {
    const { inventoryCounts, sortedObject } = require('./skills/util');
    return sortedObject(inventoryCounts(this._requireBot()));
  }

  skills() {
    const { SPEC } = require('./skills/util');
    return SPEC;
  }

  observe({ blocks } = {}) {
    const bot = this._requireBot();
    const { blockIds, distanceTo, isLiving, dropsNear } = require('./skills/util');
    const p = bot.entity.position;
    const radius = this.options.observe_radius;

    const nearbyBlocks = {};
    for (const name of blocks || this.options.observe_blocks) {
      const ids = blockIds(this.mcData, name);
      if (!ids) continue;
      const found = bot.findBlocks({ matching: ids, maxDistance: radius, count: 1 });
      if (found.length) nearbyBlocks[name] = round1(distanceTo(bot, found[0].offset(0.5, 0.5, 0.5)));
    }
    const nearbyEntities = Object.values(bot.entities)
      .filter((e) => isLiving(e, bot.entity.id) && e.type !== 'player' && e.position && distanceTo(bot, e.position) <= radius)
      .map((e) => ({ id: e.name, distance: round1(distanceTo(bot, e.position)) }))
      .sort((a, b) => a.distance - b.distance)
      .slice(0, this.options.observe_entities);
    const drops = dropsNear(bot, p, this.options.collect_radius)
      .map(({ entity, item }) => ({ item: item.name, count: item.count, distance: round1(distanceTo(bot, entity.position)) }));

    const here = bot.blockAt(p.floored());
    const armor = {};
    ['head', 'chest', 'legs', 'feet'].forEach((slot, i) => {
      const item = bot.inventory.slots[5 + i];
      if (item) armor[slot] = item.name;
    });
    return {
      position: { x: round1(p.x), y: round1(p.y), z: round1(p.z) },
      dimension: bot.game && bot.game.dimension,
      biome: this._biomeName(here),
      time_of_day: bot.time ? bot.time.timeOfDay : null,
      health: bot.health,
      food: bot.food,
      experience: { level: bot.experience.level, points: bot.experience.points },
      held: bot.heldItem ? bot.heldItem.name : null,
      armor,
      inventory: this.inventory(),
      nearby_blocks: nearbyBlocks,
      nearby_entities: nearbyEntities,
      nearby_drops: drops,
    };
  }

  // Biome names come from the server's registry codec (sent at login), which also covers
  // custom biomes from world-generation datapacks. Block objects cache an empty table.
  _biomeName(block) {
    if (!block || !block.biome) return null;
    const entry = this.bot.registry.biomes && this.bot.registry.biomes[block.biome.id];
    return (entry && entry.name) || block.biome.name || null;
  }

  // --- acting ----------------------------------------------------------------------------

  act({ skill, args } = {}) {
    // One action at a time, in arrival order.
    const run = this.queue.then(() => this._act(skill, args));
    this.queue = run.catch(() => {});
    return run;
  }

  async _act(name, rawArgs) {
    const bot = this._requireBot();
    const { SKILLS, parseArgs } = require('./skills');
    const { SkillError, inventoryCounts, inventoryDiff, syncWindow, withTimeout } = require('./skills/util');
    const result = { skill: name, args: rawArgs || {}, status: 'ok', message: '', produced: {}, consumed: {}, details: {}, ticks: 0, ms: 0 };

    const skill = SKILLS[name];
    if (!skill) {
      return { ...result, status: 'invalid_args', message: `unknown skill '${name}'; known: ${Object.keys(SKILLS).join(', ')}` };
    }
    let args;
    try {
      args = parseArgs(skill, rawArgs);
    } catch (e) {
      return { ...result, status: e.status || 'invalid_args', message: e.message };
    }
    result.args = args;

    await syncWindow(bot, bot.inventory);
    const before = inventoryCounts(bot);
    const startAge = bot.time.age;
    const startMs = Date.now();
    const ctx = this._context();
    this.actions += 1;

    const running = skill.run(ctx, args);
    try {
      const outcome = await withTimeout(running, this.options.action_timeout_ms,
        () => new SkillError('failed', `action timed out after ${this.options.action_timeout_ms} ms`));
      result.message = outcome.message || '';
      result.details = outcome.details || {};
    } catch (e) {
      ctx.aborted = true;
      if (e instanceof SkillError) {
        result.status = e.status;
        result.message = e.message;
        result.details = e.details || {};
      } else {
        result.status = 'failed';
        result.message = e && e.message ? e.message : String(e);
      }
      // Give an abandoned skill a moment to notice ctx.aborted before cleaning up under it.
      await Promise.race([running.catch(() => {}), new Promise((r) => setTimeout(r, 2000))]);
    }
    await this._cleanup();
    if (!this.bot) {
      return { ...result, status: 'failed', message: `${result.message} (disconnected)`.trim() };
    }
    await syncWindow(bot, bot.inventory);
    const diff = inventoryDiff(before, inventoryCounts(bot));
    result.produced = diff.produced;
    result.consumed = diff.consumed;
    result.ticks = bot.time.age !== null && startAge !== null ? bot.time.age - startAge : 0;
    result.ms = Date.now() - startMs;
    return result;
  }

  _context() {
    const ctx = {
      bot: this.bot,
      mcData: this.mcData,
      truth: this.truth,
      options: this.options,
      state: this.state,
      baseMovementSettings: this._movementSettings(),
      knownItemEntities: new Set(Object.values(this.bot.entities).filter((e) => e.name === 'item').map((e) => e.id)),
      aborted: false,
      check() {
        if (ctx.aborted) throw new Error('aborted');
        if (!ctx.bot.entity) throw new Error('disconnected');
      },
    };
    return ctx;
  }

  async _cleanup() {
    const bot = this.bot;
    if (!bot) return;
    try {
      bot.pathfinder.stop();
      bot.pathfinder.setGoal(null);
    } catch (_) { /* ignore */ }
    try { bot.clearControlStates(); } catch (_) { /* ignore */ }
    try { if (bot.targetDigBlock) bot.stopDigging(); } catch (_) { /* ignore */ }
    if (bot.currentWindow) {
      try { bot.closeWindow(bot.currentWindow); } catch (_) { /* ignore */ }
    }
    if (bot.inventory.selectedItem) {
      try {
        await bot.putSelectedItemRange(bot.inventory.inventoryStart, bot.inventory.inventoryEnd, bot.inventory, null);
      } catch (_) { /* ignore */ }
    }
    await bot.waitForTicks(1).catch(() => {});
  }

  async close() {
    const bot = this.bot;
    this.bot = null;
    if (!bot) return { closed: false };
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 3000);
      bot.once('end', () => { clearTimeout(timer); resolve(); });
      try { bot.quit(); } catch (_) { clearTimeout(timer); resolve(); }
    });
    return { closed: true };
  }
}

module.exports = { Body, mineflayerAvailable, mergeOptions, DEFAULT_OPTIONS };
