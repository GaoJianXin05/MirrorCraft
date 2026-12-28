---
title: Recipes in Java 1.19
tags: [recipes, crafting, smelting, blasting, smoking, stonecutting, smithing, ingredients, result count]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Recipe_(Java_Edition)
---

# Recipe types in 1.19

The vanilla 1.19 data has 1,089 recipe files. Their types, with the fields each one uses:

| Type | Fields | Vanilla count |
| --- | --- | --- |
| `minecraft:crafting_shaped` | `pattern`, `key`, `result {item, count}`, `group` | 556 |
| `minecraft:crafting_shapeless` | `ingredients` (1–9), `result {item, count}`, `group` | 198 |
| `minecraft:stonecutting` | `ingredient`, `result` (item id), `count` | 201 |
| `minecraft:smelting` | `ingredient`, `result` (item id), `experience`, `cookingtime`, `group` | 70 |
| `minecraft:blasting` | same as smelting | 24 |
| `minecraft:smoking` | same as smelting | 9 |
| `minecraft:campfire_cooking` | same as smelting | 9 |
| `minecraft:smithing` | `base`, `addition`, `result {item}` | 9 |
| `minecraft:crafting_special_*` | only `type`; behaviour is hard-coded | 13 |

The special types are armordye, bannerduplicate, bookcloning, firework_rocket, firework_star,
firework_star_fade, mapcloning, mapextending, repairitem, shielddecoration,
shulkerboxcoloring, suspiciousstew and tippedarrow. Their output cannot be changed by data.

# Differences from current versions

Current references describe newer formats. In 1.19:

- there is no `category` field (added in 1.19.3) and no `show_notification`;
- an ingredient is an object, `{"item": "minecraft:raw_iron"}` or
  `{"tag": "minecraft:logs"}`, or a list of such objects meaning "any of these". Plain
  strings such as `"#minecraft:logs"` are a later format;
- a crafting result is `{"item": ..., "count": ...}` with count 1–64; item components do not
  exist;
- smithing is the single 1.19 type with `base`, `addition` and `result` (the netherite
  upgrade). The 1.20 split into `smithing_transform` and `smithing_trim` does not apply.

# Cooking recipes always produce one item

In smelting, blasting, smoking and campfire recipes the `result` is a plain item id string,
for example `"result": "minecraft:iron_ingot"`. There is no count, so **a cooking recipe always
yields exactly one item in 1.19.** The recipe can change *which* item comes out, not how many.

Consequences for rule design:

- "smelting raw iron yields two ingots" or "three nuggets" cannot be written as a 1.19 recipe;
- to change quantities on a smelting route, change an upstream count instead:
  - a drop count (`loot_count` on `minecraft:blocks/iron_ore`);
  - a crafting count (`recipe_output` with `count`);
- `cookingtime` is in ticks (20 per second), with defaults:
  - 200 for smelting;
  - 100 for blasting and smoking;
  - campfire cooking uses 600 in vanilla files.

  Shorter times only change how long the agent waits.
- a single cooking recipe may accept several inputs. `minecraft:iron_nugget_from_smelting`
  takes any iron tool, iron or chainmail armor piece and iron horse armor and gives one iron
  nugget.

# Crafting grids

- The inventory has a 2x2 grid; anything larger needs a crafting table (3x3). A shaped
  pattern has up to 3 rows of up to 3 symbols; a space is an empty slot.
- A shaped recipe matches its mirror image too, and it can sit anywhere in the grid.
- Examples from the 1.19 data:
  - sticks: two planks stacked vertically give 4 `minecraft:stick`;
  - a crafting table: 2x2 of any planks;
  - a furnace: 8 of `#minecraft:stone_crafting_materials` in a ring;
  - a blast furnace: 5 iron ingots, a furnace and 3 smooth stone.

# Unlocking and the recipe book

- Crafting never requires a recipe to be unlocked. The `doLimitedCrafting` game rule, off by
  default, changes this.
- The recipe book only displays recipes. Vanilla unlocks entries through advancements under
  `minecraft:recipes/...`. Those are advancements: MirrorCraft never changes them.
- The server sends its recipe list to the client, so an overridden recipe keeps its id but
  shows its Mirror result in the client's book. MirrorCraft's body never reads the recipe
  book or predicts results from recipe data. It puts the inputs in the grid or station and
  reports what the server produces, so a hidden rule is only learned from outcomes.

# How MirrorCraft edits recipes

| Goal | Operator |
| --- | --- |
| different result item or count | `recipe_output` |
| require a different input | `recipe_ingredient` |
| stop accepting one of several inputs | `recipe_exclude` |
| move a cooking recipe to another station | `recipe_station` |
| make processing an item yield something else | `process_output` |
| disable a recipe | `recipe_remove` |
| add a new recipe | `recipe_add` (only found by experiment; pair it with a change that breaks the usual route) |

Exact parameters: `mirrorcraft rules ops`.
