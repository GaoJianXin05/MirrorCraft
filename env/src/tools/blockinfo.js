#!/usr/bin/env node
'use strict';
// Print the hard-coded block, item and entity properties that the server's data generator does
// not export (and datapacks cannot change), as JSON on stdout:
//
//   node env/src/tools/blockinfo.js 1.19 > blockinfo.json
//
// requires_tool: the block drops nothing unless broken with a correct tool. Which tools are
// correct is data-driven (mineable/* and needs_*_tool tags) and is NOT taken from here.

const version = process.argv[2];
if (!version) {
  process.stderr.write('usage: blockinfo.js <minecraft version>\n');
  process.exit(2);
}
const mcData = require('minecraft-data')(version);
if (!mcData) {
  process.stderr.write(`minecraft-data has no data for ${version}\n`);
  process.exit(1);
}

const blocks = {};
for (const b of mcData.blocksArray) {
  blocks[b.name] = {
    requires_tool: !!b.harvestTools && Object.keys(b.harvestTools).length > 0,
    hardness: b.hardness,
    diggable: !!b.diggable,
    solid: b.boundingBox === 'block',
  };
}
const items = {};
for (const i of mcData.itemsArray) items[i.name] = { stack_size: i.stackSize };
const entities = {};
for (const e of mcData.entitiesArray) entities[e.name] = { type: e.type, category: e.category };

process.stdout.write(JSON.stringify({ version: mcData.version.minecraftVersion, blocks, items, entities }));
