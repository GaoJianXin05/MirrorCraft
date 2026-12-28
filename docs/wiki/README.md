---
title: MirrorCraft wiki
---

# MirrorCraft wiki

[English README](../README.md) ｜ [中文说明](../README.zh.md)

Notes for people (and coding agents) designing rule manifests. It covers the parts of Minecraft Java
1.19 that rule and world datapacks touch, and MirrorCraft's own design guidance.

| Page | What it covers |
| --- | --- |
| [Data packs](minecraft/datapacks.md) | layout, `pack_format`, overriding, loading, what packs cannot change |
| [Recipes](minecraft/recipes.md) | every 1.19 recipe type and its fields, ingredients, grids, unlocking |
| [Loot tables](minecraft/loot-tables.md) | pools, entries, functions, conditions, ore and mob drops |
| [Mining and tools](minecraft/mining-and-tools.md) | tool tiers, tier tags, which blocks need which pickaxe |
| [Smelting and fuel](minecraft/smelting-and-fuel.md) | furnace, blast furnace, smoker, fuel, recycling into nuggets |
| [Enchanting](minecraft/enchanting.md) | the enchanting table route and what is hard-coded |
| [Advancements](minecraft/advancements.md) | the story advancements the paper's tasks are judged by |
| [World generation](minecraft/world-generation.md) | world presets, single-biome worlds, ore placement |
| [中英术语对照](minecraft/glossary-zh.md) | official Chinese names of route items, blocks and concepts, with their ids |
| [Design principles](mirrorcraft/design-principles.md) | what a valid Mirror rule is and how it is checked |
| [Design patterns](mirrorcraft/design-patterns.md) | patterns that work and anti-patterns the Judge rejects |
| [Paper rule suites](mirrorcraft/paper-rule-suites.md) | the paper's six suites M01–M06 as worked examples |

Operator reference is generated from the operator registry (`mirrorcraft rules ops`), and
facts about individual recipes, drops and task routes come from the extracted game data
(`mirrorcraft rules vanilla`, `mirrorcraft rules catalog`).

## Conventions

- Everything describes **Java Edition 1.19 (pack_format 10)** unless a page says otherwise.
  Current online references describe newer versions whose formats differ (singular folder
  names, item components, cooking results with counts).
- Formats and numbers were checked against the 1.19 server's own data generator output. When
  the wiki and the extracted data disagree, the data wins: fix the page.
- Write game ids with their namespace (`minecraft:raw_iron`, `minecraft:blocks/iron_ore`,
  `#minecraft:logs`) so they can be checked against the extracted data.
- Every page has front matter with `title`, `tags`, `applies_to` and `sources`.
- Pages are original summaries written for MirrorCraft. The sources are listed for
  verification and further reading; their text is not copied. Minecraft Wiki content is
  licensed CC BY-NC-SA 3.0.

## Adding a page

Add a Markdown page under `minecraft/` or `mirrorcraft/` and link it from the table above.
