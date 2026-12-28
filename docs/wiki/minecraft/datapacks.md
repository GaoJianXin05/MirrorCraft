---
title: Data packs in Java 1.19
tags: [datapack, pack.mcmeta, pack_format, override, reload, server, limits]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Data_pack
  - https://minecraft.wiki/w/Tutorial:Importing_a_data_pack
---

# Layout of a 1.19 data pack

A data pack is a folder or a zip. Its root holds `pack.mcmeta` and a `data/` tree:

```
pack.mcmeta                                  {"pack": {"pack_format": 10, "description": "..."}}
data/<namespace>/recipes/<id>.json
data/<namespace>/loot_tables/blocks/<block>.json
data/<namespace>/loot_tables/entities/<mob>.json
data/<namespace>/tags/items/<name>.json       (also tags/blocks, tags/entity_types, ...)
data/<namespace>/functions/<name>.mcfunction
data/<namespace>/advancements/<path>.json      (MirrorCraft never writes these)
data/<namespace>/dimension/, dimension_type/, worldgen/...   (world generation)
```

- `pack_format` 10 covers 1.19 to 1.19.3; 1.19.4 uses 12. MirrorCraft reads the number
  from the server jar instead of assuming it.
- 1.19 folder names are plural: `recipes`, `loot_tables`, `functions`, `tags/items`,
  `tags/blocks`. Java 1.21 renamed them to singular, so tutorials written for current
  versions produce packs that 1.19 silently ignores.
- An id maps to a path: recipe `minecraft:iron_ingot_from_smelting_raw_iron` lives at
  `data/minecraft/recipes/iron_ingot_from_smelting_raw_iron.json`; loot table
  `minecraft:blocks/iron_ore` at `data/minecraft/loot_tables/blocks/iron_ore.json`.

# Overriding vanilla content

- Vanilla content is itself a built-in data pack. A file at the same path in a pack loaded
  later replaces the earlier file completely. Recipes and loot tables are never merged.
- Tags are the exception. A tag file appends its values to the lists of earlier packs unless
  it sets `"replace": true`.
- The pack order is stored with the world. When two packs provide the same file, the later
  one wins.
- 1.19 has no way to delete a recipe or a loot table. Overriding is the only tool. To
  disable a recipe, override it with one no survival player can use: MirrorCraft's
  `recipe_remove` writes a barrier-to-barrier recipe.

# Installing packs on a server

- Put the zip or folder in `<world>/datapacks/` before the server starts. Packs found at
  start-up are enabled. MirrorCraft's server manager copies each Mirror's `pack.zip` into
  the Mirror copy of the world this way.
- `/datapack list` shows enabled and available packs.
- `/reload` reloads recipes, loot tables, tags, advancements, functions, predicates and item
  modifiers on a running server.
- World-generation files only act when terrain is generated. A world-generation pack must
  be present when the world is created; chunks that already exist do not change.

# Errors and validation

- A malformed recipe or loot table is reported in the server log and that file does not
  load. The server keeps running, so the failure is easy to miss: always check the log after
  loading a pack.
- Some pack-level errors stop the world from loading, for example a tag that names an entry
  that does not exist.
- MirrorCraft validates every change against the extracted 1.19 data before it writes a pack:
  - unknown recipes, loot tables, blocks and items are rejected;
  - parameters are range-checked;
  - the same manifest always compiles to the same bytes.

# What a 1.19 data pack cannot change

Rules a Mirror can express are limited to recipes, loot tables and tags. The following are
hard-coded in 1.19 and stay as in Vanilla:

- block hardness and mining speed;
- whether a block needs a correct tool to drop anything (stone and ores do, logs and dirt do
  not). Only the minimum tier is a tag;
- furnace fuel values;
- enchanting table offers, their level costs and lapis costs;
- item properties such as durability, stack size and armor points;
- mob behaviour and spawning in an existing world.

Advancements are data-driven, but a Mirror must never change them. They are the success judge,
identical in the Vanilla and the Mirror world.
