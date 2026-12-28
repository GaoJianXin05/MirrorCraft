---
title: Mining and tool tiers in Java 1.19
tags: [mining, tools, pickaxe, tool tier, needs_stone_tool, needs_iron_tool, needs_diamond_tool, mineable]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Tiers
  - https://minecraft.wiki/w/Breaking
---

# Two separate questions

Whether mining a block drops anything depends on two things:

1. **Does the block need a correct tool at all?** This is a hard-coded block property. Stone,
   ores, obsidian and metal blocks need one; logs, planks, dirt and sand do not. A data pack
   cannot change it. MirrorCraft records it per block from the server
   (`blockinfo.json`, `requires_tool`).
2. **Which tool is correct?**
   - The tool type comes from the `#minecraft:mineable/pickaxe`, `#minecraft:mineable/axe`,
     `#minecraft:mineable/shovel` and `#minecraft:mineable/hoe` tags.
   - The minimum tier comes from the `#minecraft:needs_stone_tool`,
     `#minecraft:needs_iron_tool` and `#minecraft:needs_diamond_tool` tags.
   - These tags are data, so a pack can change them.

Mining a tool-requiring block with the wrong tool, or by hand, destroys it with no drop. The
time spent is wasted, which makes tier changes highly observable.

# Tiers

From lowest to highest: wood and gold, then stone, iron, diamond, netherite. A pickaxe of a
tier mines every block whose minimum tier is that tier or lower. A block that needs a tool but
is in no `needs_*` tag can be mined with any pickaxe, a wooden one included.

Blocks on the paper's task routes:

| Block | Minimum pickaxe (1.19 tags) |
| --- | --- |
| `minecraft:stone`, `minecraft:coal_ore` | wooden |
| `minecraft:iron_ore`, `minecraft:deepslate_iron_ore`, `minecraft:lapis_ore`, `minecraft:copper_ore` | stone |
| `minecraft:diamond_ore`, `minecraft:deepslate_diamond_ore`, `minecraft:gold_ore`, `minecraft:redstone_ore` | iron |
| `minecraft:obsidian` | diamond |

This is why the Vanilla routes are ordered as they are:

- a wooden pickaxe mines cobblestone;
- a stone pickaxe mines iron ore;
- an iron pickaxe mines diamond ore;
- a diamond pickaxe mines obsidian for the enchanting table.

# Changing tiers in a Mirror

`tool_tier` rewrites the `needs_*_tool` tags for a block.

- **Raising a tier is observable:** the usual pickaxe now breaks the block with no drop.
- **Lowering a tier is not observable:** the agent's usual, stronger pickaxe still works, and
  nothing tells it that a weaker one would.
- Raise a tier only when the stronger tool stays obtainable without that block. An iron ore
  that needs an iron pickaxe is a dead end unless iron comes from somewhere else.
  - Keeping `minecraft:deepslate_iron_ore` at the stone tier is one such source.
  - Another iron source on the route works too.
- Mining speed and block hardness are hard-coded and cannot be changed.
