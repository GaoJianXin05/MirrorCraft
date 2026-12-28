---
title: Smelting, stations and fuel in Java 1.19
tags: [smelting, furnace, blast furnace, smoker, fuel, coal, nuggets, raw iron, processing]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Smelting
  - https://minecraft.wiki/w/Fuel
---

# Three stations, three recipe types

| Station | Recipe type | Accepts | Vanilla time |
| --- | --- | --- | --- |
| furnace | `minecraft:smelting` | everything smeltable | 200 ticks (10 s) |
| blast furnace | `minecraft:blasting` | ores, raw metals, metal tools and armor | 100 ticks |
| smoker | `minecraft:smoking` | food | 100 ticks |

- A station only starts working on an input when a recipe of its own type accepts that input.
- Moving a recipe to another station (`recipe_station`) removes it from the old one. The usual
  action then visibly fails: the furnace never starts.
- Station recipes in 1.19:
  - a furnace needs 8 cobblestone-like blocks (`#minecraft:stone_crafting_materials`);
  - a blast furnace needs 5 iron ingots, a furnace and 3 smooth stone;
  - a smoker needs a furnace and 4 logs.
- A blast furnace therefore needs iron. Moving iron smelting into it is a dead end unless iron
  ingots come from elsewhere.

# Raw materials and ingots

- 1.19 ores drop raw materials, which are smelted into ingots. Smelting and blasting give the
  same single ingot:
  - `minecraft:iron_ingot_from_smelting_raw_iron`;
  - `minecraft:iron_ingot_from_blasting_raw_iron`.
- Separate recipes also smelt the ore blocks themselves (obtained with Silk Touch).
- Every cooking recipe yields exactly one item: see recipes.
- Iron tools, iron and chainmail armor and iron horse armor smelt into one
  `minecraft:iron_nugget`. The recipe is `minecraft:iron_nugget_from_smelting`, with a
  blasting variant. Nine nuggets make an ingot. MirrorCraft's `process_output` re-routes one
  of these inputs to another result.

# Fuel

Fuel values are hard-coded in 1.19; a data pack cannot change them. Common fuels and how many
items each smelts:

| Fuel | Items smelted |
| --- | --- |
| coal, charcoal | 8 |
| block of coal | 80 |
| lava bucket | 100 |
| blaze rod | 12 |
| log, planks | 1.5 |
| stick | 0.5 |

- Coal is the typical fuel on the paper's routes. MirrorCraft's world profile lists it under
  `typical_fuels`, so a change to coal drops counts as on-route.
- The body chooses fuel from the agent's inventory automatically. The `smelt` skill fails
  with `no_fuel` when nothing usable is owned.

# Experience

Cooking recipes award experience (`experience` field; 0.7 for an iron ingot). In the paper's
setup agents start at level 100, so experience never limits enchanting.
