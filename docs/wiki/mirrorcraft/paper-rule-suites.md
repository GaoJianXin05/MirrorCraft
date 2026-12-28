---
title: The paper's rule suites M01-M06
tags: [paper, examples, rule suites, scarcity, shortcuts, yield, compressed drops, route substitution, redistribution]
applies_to: MirrorCraft paper preset (presets/paper/rules)
sources:
  - MirrorCraft paper, Section J and Figure 5 (arXiv:2607.29218)
---

# Six suites, sixty Mirror worlds

The paper pairs six rule suites with each of its ten Vanilla worlds, giving 60 Mirror worlds.
All six target the same three tasks: iron_armor, diamond and enchantment. Each suite has one
theme, and every rule in it serves that theme. They are written as manifests in
`presets/paper/rules/M01.yaml` to `M06.yaml`. Build them with:

```
mirrorcraft -c presets/paper/config.yaml suite add presets/paper/rules/*.yaml
```

# M01: Quantity scarcity

Lower yields add gathering and repeated processing to familiar routes:

- a log yields two planks instead of four;
- two planks yield one stick;
- raw iron smelts into iron nuggets instead of an ingot;
- three sugar canes yield one paper.

The paper's version gives three nuggets per raw iron. 1.19 cooking recipes always give one
item, so the manifest gives one nugget (see recipes).

# M02: Byproduct shortcuts (requested)

Task resources become byproducts of other actions:

- a log drops four planks;
- iron ore also drops an ingot;
- diamond ore also drops obsidian;
- sugar cane also drops leather;
- the book recipe yields an enchanting table.

These are shortcuts on purpose, so the static report shows warnings that the theme accepts.

# M03: Yield expansion (requested)

Expanded and substituted outputs shorten routes:

- a log yields six planks;
- the diamond-pickaxe recipe yields a netherite pickaxe;
- three sugar canes yield a book;
- diamond ore yields two diamonds and a lapis lazuli.

The paper also lets raw iron smelt into two ingots. 1.19 cannot express this, so the manifest
omits it.

# M04: Compressed resource drops

Mining coal, iron, diamond and lapis ores yields the storage block, which crafting unpacks.
Cows also drop a bookshelf. Each resource needs one extra crafting call. In the paper,
telling ReAct the rules removed its drop under M05 but left most of its drop under M04.
Knowing a rule is not the same as acting on it.

# M05: Route substitution

Tool production becomes an ordered detour:

- the furnace recipe yields a blast furnace;
- iron and diamond pickaxe recipes yield the matching hoes;
- smelting or blasting an iron hoe yields an iron pickaxe;
- blasting a diamond hoe yields a diamond pickaxe.

This uses `process_output`, because Vanilla has no recipe for smelting a diamond hoe.

# M06: Byproduct redistribution

Task inputs move to ordinary gathering:

- a log drops four planks and two sticks;
- iron ore adds paper;
- diamond ore adds lapis;
- lapis ore adds obsidian;
- cows add paper.

# What the suites teach

- One theme per suite keeps the rules interpretable: an agent that notices one rule can
  guess the others.
- Rules span all three tasks' routes (wood, iron, diamond, enchanting inputs), so every task
  meets at least one rule early.
- Each suite has four or five rules, inside the "two to six" guidance.
- Shortcut suites (M02, M03) are legitimate when the suite asks for them. Elsewhere the same
  rules would be revision reasons.
