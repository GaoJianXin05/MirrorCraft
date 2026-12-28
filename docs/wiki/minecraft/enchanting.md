---
title: Enchanting in Java 1.19
tags: [enchanting, enchanting table, lapis lazuli, book, obsidian, experience, enchant_item]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Enchanting_Table
  - https://minecraft.wiki/w/Enchanting
---

# The route to an enchanting table

The enchanting table recipe is shaped: a book on top, diamond–obsidian–diamond in the
middle, and three obsidian at the bottom. In total:

- 1 `minecraft:book`, from 3 `minecraft:paper` and 1 `minecraft:leather` (shapeless). Paper
  comes 3 at a time from 3 `minecraft:sugar_cane` in a row, and leather comes from cows;
- 2 `minecraft:diamond`;
- 4 `minecraft:obsidian`. Obsidian forms where flowing water meets a lava source, and only a
  diamond pickaxe mines it, which costs 3 more diamonds and 2 sticks.

So the Vanilla enchantment task needs at least 5 diamonds, an iron pickaxe to mine them, and
a diamond pickaxe for the obsidian. The paper's milestones follow this chain:
`minecraft:story/mine_diamond`, then `minecraft:story/form_obsidian`, then
`minecraft:story/enchant_item`.

# Enchanting itself

- Put an enchantable item and `minecraft:lapis_lazuli` in the table, then pick one of three
  offers.
- The offers cost 1, 2 or 3 lapis and the same number of levels. Their required level grows
  with the number of bookshelves nearby, up to 15.
- Lapis comes from `minecraft:lapis_ore` (stone pickaxe or better). In 1.19 it generates
  from the bottom of the world up to y = 64, densest around y = 0.
- In our setup agents start at experience level 100, so levels never limit the task.
- Completing any enchantment grants `minecraft:story/enchant_item`, which completes the
  enchantment task.

# What a Mirror can and cannot change here

- Hard-coded in 1.19: the offers, their costs, the lapis requirement and what can be enchanted.
- Data, so changeable:
  - the table, book and paper recipes;
  - the drops of `minecraft:blocks/lapis_ore`, `minecraft:blocks/obsidian` and
    `minecraft:entities/cow`;
  - the tool tier of obsidian.
- The paper's M03 and M06 suites make diamond ore also drop lapis, so lapis becomes a
  byproduct of a step the agent takes anyway. The enchantment step itself never changes.
