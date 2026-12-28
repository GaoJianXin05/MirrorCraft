'use strict';
// What the *server* says, as opposed to what vanilla data predicts.
//
// Mirror datapacks can change block and item tags (for example which pickaxe tier counts as
// the correct tool for an ore), so the body never decides those questions from the bundled
// minecraft-data tables when the server has told it otherwise:
//   - tags: the server sends every block/item tag of its active datapacks at login
//     (`tags` packet). Tool correctness and fast-tool choice are computed from these.
//   - blocks: Mineflayer marks a dug block as air locally before the server confirms. The
//     tracker listens to the raw block update packets so a dig only counts once the server
//     has actually removed the block.
//
// Only properties that datapacks cannot change come from minecraft-data (e.g. whether a block
// needs a correct tool at all, which is hard-coded per block).

const TOOL = /^(wooden|stone|iron|golden|diamond|netherite)_(pickaxe|axe|shovel|hoe|sword)$/;
const TIER = { wooden: 0, golden: 0, stone: 1, iron: 2, diamond: 3, netherite: 4 };
const NEEDS = [
  ['minecraft:needs_diamond_tool', 3],
  ['minecraft:needs_iron_tool', 2],
  ['minecraft:needs_stone_tool', 1],
];

function toolOf(name) {
  const m = TOOL.exec(name || '');
  return m ? { material: m[1], kind: m[2], tier: TIER[m[1]] } : null;
}

function posKey(p) {
  return `${p.x},${p.y},${p.z}`;
}

class ServerTruth {
  constructor(bot) {
    this.bot = bot;
    this.blockTags = new Map();
    this.itemTags = new Map();
    this.tagsReceived = false;
    this.watches = new Map();
    const client = bot._client;
    client.on('tags', (packet) => this._onTags(packet));
    client.on('block_change', (p) => this._onBlock(p.location.x, p.location.y, p.location.z, p.type));
    client.on('multi_block_change', (p) => this._onMulti(p));
  }

  // --- tags -----------------------------------------------------------------------------

  _onTags(packet) {
    for (const group of packet.tags || []) {
      const target = group.tagType === 'minecraft:block' ? this.blockTags
        : group.tagType === 'minecraft:item' ? this.itemTags : null;
      if (!target) continue;
      target.clear();
      for (const tag of group.tags || []) target.set(tag.tagName, new Set(tag.entries));
    }
    this.tagsReceived = this.blockTags.size > 0;
  }

  blockHasTag(tag, blockId) {
    const set = this.blockTags.get(tag);
    return !!set && set.has(blockId);
  }

  // Hard-coded block property: does it drop anything without a correct tool?
  static requiresTool(block) {
    return !!block.harvestTools && Object.keys(block.harvestTools).length > 0;
  }

  // Is `item` a correct tool for drops from `block`, according to the server's tags?
  isCorrectTool(item, block) {
    if (!ServerTruth.requiresTool(block)) return true;
    if (!item) return false;
    const tool = toolOf(item.name);
    if (tool && tool.kind !== 'sword' && this.tagsReceived) {
      if (!this.blockHasTag(`minecraft:mineable/${tool.kind}`, block.type)) return false;
      for (const [tag, tier] of NEEDS) {
        if (tool.tier < tier && this.blockHasTag(tag, block.type)) return false;
      }
      return true;
    }
    // Swords, shears and servers that sent no tags: fall back to the bundled table.
    return !!block.harvestTools[item.type];
  }

  // Does the tool's kind speed up breaking this block (mineable/<kind> tag)?
  isFastTool(item, block) {
    const tool = item && toolOf(item.name);
    if (!tool) return false;
    if (tool.kind === 'sword') return false;
    if (this.tagsReceived) return this.blockHasTag(`minecraft:mineable/${tool.kind}`, block.type);
    return typeof block.material === 'string' && block.material.includes(`mineable/${tool.kind}`);
  }

  // Best owned tool for breaking `block`: correct for drops when the block needs one, fast,
  // then highest tier. Returns {ok, item}; ok=false means a correct tool is needed but none
  // is owned.
  bestTool(block) {
    const needs = ServerTruth.requiresTool(block);
    let best = null;
    let bestScore = -Infinity;
    for (const item of this.bot.inventory.items()) {
      const tool = toolOf(item.name);
      const correct = this.isCorrectTool(item, block);
      if (needs && !correct) continue;
      const fast = this.isFastTool(item, block);
      if (!fast && !(needs && correct)) continue;
      const score = (fast ? 10 : 0) + (tool ? tool.tier : 0);
      if (score > bestScore) {
        bestScore = score;
        best = item;
      }
    }
    return { ok: !needs || !!best, item: best };
  }

  // --- block updates ----------------------------------------------------------------------

  _onBlock(x, y, z, stateId) {
    const w = this.watches.get(`${x},${y},${z}`);
    if (!w) return;
    w.stateId = stateId;
    w.updates += 1;
    for (const fn of w.listeners) fn(stateId);
  }

  _onMulti(packet) {
    const base = packet.chunkCoordinates;
    if (!base) return;
    for (const record of packet.records || []) {
      const r = typeof record === 'bigint' ? Number(record) : record;
      if (typeof r !== 'number') continue;
      const bx = Math.floor(r / 256) % 16;
      const bz = Math.floor(r / 16) % 16;
      const by = r % 16;
      const stateId = Math.floor(r / 4096);
      this._onBlock(base.x * 16 + bx, base.y * 16 + by, base.z * 16 + bz, stateId);
    }
  }

  // Watch a position for server block updates. `waitFor(pred, ms)` resolves to the state id
  // the server reported once pred(stateId) holds, or null on timeout.
  watch(pos) {
    const key = posKey(pos);
    const w = { stateId: null, updates: 0, listeners: new Set() };
    this.watches.set(key, w);
    return {
      get stateId() { return w.stateId; },
      get updates() { return w.updates; },
      waitFor: (pred, ms) => new Promise((resolve) => {
        if (w.stateId !== null && pred(w.stateId)) return resolve(w.stateId);
        const timer = setTimeout(() => { w.listeners.delete(fn); resolve(null); }, ms);
        const fn = (s) => {
          if (!pred(s)) return;
          clearTimeout(timer);
          w.listeners.delete(fn);
          resolve(s);
        };
        w.listeners.add(fn);
      }),
      dispose: () => {
        if (this.watches.get(key) === w) this.watches.delete(key);
      },
    };
  }
}

module.exports = { ServerTruth, toolOf, posKey };
