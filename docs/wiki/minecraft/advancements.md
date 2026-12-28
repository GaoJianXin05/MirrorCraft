---
title: Story advancements used as task milestones
tags: [advancements, milestones, tasks, success judge, inventory_changed, story]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Advancement
---

# Advancements are the success judge

MirrorCraft judges tasks with the server's own advancements. The advancement files are
identical in the Vanilla and the Mirror world, because a rule pack never touches them. A task
is an ordered list of advancement milestones; the last one means success. Progress is the
deepest milestone reached.

# The story advancements on the paper's routes

Every criterion below is `minecraft:inventory_changed`: the advancement fires the moment the
item enters the inventory, however it got there.

| Advancement | Fires when the inventory gains |
| --- | --- |
| `minecraft:story/mine_stone` | any item in `#minecraft:stone_tool_materials` (cobblestone, blackstone, cobbled deepslate) |
| `minecraft:story/upgrade_tools` | a `minecraft:stone_pickaxe` |
| `minecraft:story/smelt_iron` | a `minecraft:iron_ingot` |
| `minecraft:story/iron_tools` | a `minecraft:iron_pickaxe` |
| `minecraft:story/obtain_armor` | any one of `minecraft:iron_helmet`, `minecraft:iron_chestplate`, `minecraft:iron_leggings`, `minecraft:iron_boots` |
| `minecraft:story/mine_diamond` | a `minecraft:diamond` |
| `minecraft:story/form_obsidian` | a `minecraft:obsidian` |
| `minecraft:story/enchant_item` | (trigger `minecraft:enchanted_item`) enchanting any item |

The paper's tasks:

- **iron_armor**: mine_stone, upgrade_tools, smelt_iron, obtain_armor; 50 actions.
- **diamond**: mine_stone, upgrade_tools, smelt_iron, iron_tools, mine_diamond; 50 actions.
- **enchantment**: the diamond chain, then form_obsidian and enchant_item; 75 actions.

# Consequences for Mirror design

- Milestones name items, not routes. If a Mirror makes iron ingots come from somewhere else,
  `smelt_iron` still fires when the first ingot arrives, even though nothing was smelted.
  Progress stays comparable across Vanilla and Mirror worlds.
- A rule that makes a milestone item unobtainable blocks every later milestone. The static
  analyzer reports this as a hard failure.
- A rule that hands out a milestone item early, such as a cheap recipe yielding an iron
  pickaxe, skips milestones. That is a shortcut: keep it only when the suite asks for one
  (paper M02, M03).
- Custom tasks only need advancement ids (`tasks:` in the config). Target items are read from
  the final advancement's criteria.
