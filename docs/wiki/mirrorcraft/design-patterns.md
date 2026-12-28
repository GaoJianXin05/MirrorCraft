---
title: Design patterns and anti-patterns for Mirror rules
tags: [patterns, examples, swaps, substitution, scarcity, coproduct, pitfalls, judge]
applies_to: MirrorCraft rule manifests (kind=mirror)
sources:
  - MirrorCraft paper, Section J and Appendix F.5 (arXiv:2607.29218)
---

# Patterns that work

- **Swap.** Two related outputs trade places, for example:
  - smelting raw iron yields copper ingots;
  - smelting raw copper yields iron ingots.

  The usual action visibly fails and the fix is one step away.
- **Sibling substitution.** A recipe requires a sibling material, such as birch planks instead
  of any planks, or cobbled deepslate instead of cobblestone. The usual input is rejected and
  the sibling exists in the same biome or layer.
- **Yield scaling.** A recipe or drop gives fewer or more items (sticks x2, iron ore x2).
  Cheap, observable, and route-preserving as long as the count stays positive. Cooking recipes
  cannot scale in 1.19 (always one item), so scale the drop or the crafting step around them.
- **Compressed drops.** An ore drops the storage block (a raw-iron block, a block of coal),
  which crafting unpacks into nine. This adds a crafting call per resource (paper M04).
- **Coproduct.** A block or mob also drops something useful (`loot_extra`). Observable and
  rarely route-breaking. It can redistribute where task inputs come from (paper M06).
- **Tier shift with an alternative.** Raise the tool tier of one block while a related block
  keeps the old one. For example, iron ore needs an iron pickaxe, but deepslate iron ore still
  only needs a stone one.
- **Route substitution.** A tool recipe yields a related item that processing turns into the
  tool (pickaxe recipes yield hoes; blasting a hoe yields the pickaxe). This makes an ordered
  detour through other items and furnace processing (paper M05).
- **Station move with a bootstrap.** Move a processing recipe to another station only if that
  station can be built without the recipe's own output.

# Anti-patterns the Judge should reject

- **Off-route changes.** Nobody notices them during the task.
- **Loosening only.** More tools work, or there is a new recipe, but the usual action still
  works: not observable.
- **Dead ends.** The only source of a required item is removed or locked behind itself, such
  as iron smelting moved to a blast furnace, which needs iron to build.
- **Unrequested shortcuts.** A cheap recipe yields an advanced item, such as a wooden sword
  recipe yielding an iron pickaxe, and the task loses most of its route. The paper's M02 and
  M03 use shortcuts deliberately and say so; otherwise, revise.
- **Extreme scarcity.** Drops reduced to zero or near zero with no alternative make the task
  a lottery within the budget.
- **Unexplainable mappings.** An alternative source the agent has no reason to try, such as
  cooked mutton smelting into iron ingots.
- **Rules the 1.19 format cannot express.** Examples are cooking recipes with counts and
  changed fuel values. The compiler rejects these; do not design around them.
- **Interaction knots.** Many small changes that interact in ways no player could untangle
  within the action budget.
