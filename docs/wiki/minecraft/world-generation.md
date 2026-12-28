---
title: World generation in Java 1.19
tags: [world generation, worldgen, world preset, biome, single biome, ore placement, placed feature, configured feature, noise settings]
applies_to: Java Edition 1.19 (pack_format 10)
sources:
  - https://minecraft.wiki/w/Custom_world_generation
  - https://minecraft.wiki/w/World_preset_definition
  - https://minecraft.wiki/w/Dimension_definition
  - https://minecraft.wiki/w/Biome_definition_(Java_Edition)
  - https://minecraft.wiki/w/Configured_feature
  - https://minecraft.wiki/w/Placed_feature
---

# What a 1.19 world-generation pack can define

Controlled Vanilla worlds are built with world-generation packs (paper Appendix F.2,
kind=biome). The 1.19 server's data generator lists these registries, each a folder under
`data/<namespace>/worldgen/` (plus `dimension/` and `dimension_type/` at the namespace root):

- `world_preset`: which generator each dimension uses. Data-driven since 1.19.
- `biome`: climate, colours, mob spawners, carvers, and the features placed per generation
  step.
- `noise_settings` and `density_function`: terrain shape, sea level, height range, default
  blocks, and surface rules.
- `configured_feature` and `placed_feature`: what a feature is (an ore vein, a tree), and
  where and how often it is attempted.
- `configured_carver`, `structure`, `structure_set`, `template_pool`, `processor_list`,
  `flat_level_generator_preset` and `noise`.

These files only matter when terrain is generated. The pack must be installed when the world
is created, and chunks that already exist keep their terrain. Paired Vanilla and Mirror
worlds share one generated world copy, so world generation never differs between them.

# Single-biome worlds

A dimension generator chooses biomes through its `biome_source`. The source
`minecraft:fixed` uses one biome everywhere. Vanilla 1.19 ships the
`minecraft:single_biome_surface` preset:

```json
{"dimensions": {"minecraft:overworld": {"type": "minecraft:overworld",
  "generator": {"type": "minecraft:noise", "settings": "minecraft:overworld",
                "biome_source": {"type": "minecraft:fixed", "biome": "minecraft:plains"}}},
  "...": "the_nether and the_end as in the normal preset"}}
```

A custom preset is the same shape under a new id, with a custom biome or noise settings.

- A file under `dimension/` overrides that dimension of the selected preset.
- 1.19 also removed the `seed` field from generators: the world seed is always used.

# Ore placement

An ore is a configured feature of type `minecraft:ore`. Its fields:

- `size`: vein size, 0 to 64;
- `discard_chance_on_air_exposure`: 0 to 1;
- `targets`: which block state replaces which blocks. Each target is a rule test, for example
  `minecraft:tag_match` against `#minecraft:stone_ore_replaceables` or
  `#minecraft:deepslate_ore_replaceables`.

1.19's `minecraft:ore_diamond_small` has size 4, discard chance 0.5, and places diamond ore in
stone and deepslate diamond ore in deepslate.

A placed feature wraps a configured feature with placement modifiers, applied in order:

- `minecraft:count`: attempts per chunk;
- `minecraft:in_square`: spread across the chunk;
- `minecraft:height_range` with a height provider: `minecraft:uniform` or
  `minecraft:trapezoid` (densest in the middle of its range);
- `minecraft:rarity_filter`: one chunk in N;
- `minecraft:biome`: keep only where the biome lists the feature.

Diamond in vanilla 1.19 comes from three placed features, all trapezoids from 80 blocks below
to 80 blocks above the world bottom:

- `minecraft:ore_diamond`: 7 attempts per chunk;
- `minecraft:ore_diamond_buried`: 4 attempts;
- `minecraft:ore_diamond_large`: one chunk in 9.

Inside the world (y ≥ -64) diamond is therefore densest at the very bottom and ends near
y = 16.

Iron comes from:

- `minecraft:ore_iron_upper`: 90 attempts, high mountains above y = 80;
- `minecraft:ore_iron_middle`: 10 attempts, y = -24 to 56;
- `minecraft:ore_iron_small`: 10 attempts, from the bottom up to y = 72.

A biome's `features` field is a list of 11 lists, one per generation step. Ores go in the
seventh list, the `underground_ores` step.
Features that share a step must keep the same relative order in every biome.

# For world specifications

The paper's world specifications describe:

- terrain: vertical range, sea level, relief, surface blocks, water;
- resources: height bands per material, with vein size, attempts, range and air-exposure
  discard;
- ecology: trees, vegetation, decorations, passive creatures;
- runtime controls: difficulty, time, day and weather cycles.

The compiler turns these into exactly the files above. Before compiling it checks that every
resource the selected tasks need is placed somewhere reachable.
