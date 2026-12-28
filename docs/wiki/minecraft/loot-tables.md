---
title: Loot tables in Java 1.19
tags: [loot tables, drops, ores, mobs, fortune, silk touch, looting, set_count, conditions]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Loot_table
---

# Structure

A loot table decides what a block drops when broken, what a mob drops when killed, and what
chests, fishing, gifts and bartering produce.

- Block tables live at `minecraft:blocks/<block>` and mob tables at `minecraft:entities/<mob>`.
- Top level: `type`, `pools`, optional `functions`.
  - `type` names the context: `minecraft:block`, `minecraft:entity`, `minecraft:chest`,
    `minecraft:fishing`, `minecraft:gift`, `minecraft:barter`.
- Each pool has `rolls` and `bonus_rolls`, a list of `entries`, and optional `conditions` and
  `functions`. Every roll picks one entry by `weight` (default 1).
- Pools are independent. A table with two pools can drop two different things at once,
  which is how coproducts work: a cow's leather pool and beef pool.

# What vanilla 1.19 tables use

These lists come from scanning all 1,026 vanilla loot tables.

**Entries:**
- `minecraft:item` drops one item;
- `minecraft:alternatives` uses the first child whose conditions pass (silk touch first, then
  the normal drop);
- `minecraft:loot_table` drops another table;
- `minecraft:tag` drops items from a tag;
- `minecraft:dynamic` holds block-entity contents, such as a shulker box;
- `minecraft:empty` drops nothing.

**Functions:**
- `minecraft:set_count` sets a count, or adds to it when `add` is true;
- `minecraft:apply_bonus` handles Fortune. The `ore_drops` formula is used by most ores,
  `uniform_bonus_count` by redstone and glowstone, `binomial_with_bonus_count` by crops;
- `minecraft:explosion_decay` loses items in explosions;
- `minecraft:looting_enchant` adds drops with Looting;
- `minecraft:limit_count` clamps a count;
- `minecraft:furnace_smelt` gives cooked meat when the mob was on fire;
- others for names, NBT, potions and maps.

**Conditions:**
- `minecraft:match_tool` checks for Silk Touch or shears;
- `minecraft:survives_explosion`;
- `minecraft:table_bonus` gives a chance that grows with an enchantment level (leaves, gravel);
- `minecraft:random_chance` and `minecraft:random_chance_with_looting`;
- `minecraft:killed_by_player`;
- `minecraft:block_state_property` checks crop age and slab type;
- `minecraft:entity_properties`, `minecraft:damage_source_properties` and
  `minecraft:location_check`;
- logic with `minecraft:alternative` (renamed `any_of` in 1.20) and `minecraft:inverted`.

**Number providers:** a constant number, `minecraft:uniform` (`min`, `max`) and
`minecraft:binomial` (`n`, `p`).

# Ore drops

Most ore tables share one shape: an `alternatives` entry whose first child (with
`match_tool` Silk Touch) drops the ore block itself, and whose second child drops the raw
material with `apply_bonus` Fortune and `explosion_decay`. For example:

- mining `minecraft:iron_ore` without Silk Touch gives one `minecraft:raw_iron`;
- `minecraft:diamond_ore` gives one `minecraft:diamond`;
- `minecraft:coal_ore` gives one `minecraft:coal`.

Deepslate variants have their own tables (`minecraft:blocks/deepslate_iron_ore`). A rule
that should hold underground must target both variants.

Exact drops for blocks and mobs on the task routes: `mirrorcraft rules catalog` (generated
from the extracted data).

# Tools and loot

A loot table does not decide whether a pickaxe is needed. Blocks such as stone and ores only
drop anything when mined with a correct tool, and that requirement is hard-coded. The minimum
tier comes from tags (see mining-and-tools). Inside the table, tool checks only pick between
branches (Silk Touch or shears versus the normal drop).

# Mob drops relevant to the paper's tasks

- `minecraft:entities/cow` has two pools:
  - 0–2 `minecraft:leather`, plus up to 1 more per Looting level;
  - 1–3 `minecraft:beef`, cooked if the cow was on fire.
- Leather is one input of a book (3 paper + 1 leather), which the enchanting table needs.

# How MirrorCraft edits loot

| Goal | Operator |
| --- | --- |
| drop something else (one item or several) | `loot_replace` (replaces both branches, Silk Touch included) |
| drop more or fewer of the usual item | `loot_count` (0–64 or a `{min, max}` range) |
| also drop a coproduct, optionally with a chance | `loot_extra` |

A count of 0, or a range starting at 0, can make a resource scarce. Check that the task stays
solvable (`mirrorcraft rules check`).
