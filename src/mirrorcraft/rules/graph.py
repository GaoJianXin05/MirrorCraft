"""The abstract tech graph of a world: which items the body's skills can reach, and how.

Transitions are derived from a :class:`~mirrorcraft.rules.view.DataView`, so the graph of a
Mirror world is built from the compiled datapack exactly as the server would load it:

- ``mine:<block>``    (skill ``mine``)   loot table ``blocks/<block>``, correct tool per tags
- ``attack:<entity>`` (skill ``attack``) loot table ``entities/<entity>``
- ``craft:<recipe>``  (skill ``craft_grid``) crafting recipes; 3x3 ones need a crafting table
- ``process:<recipe>`` (skill ``smelt``) smelting / blasting / smoking, needs station + fuel
- ``enchant``         (skill ``enchant``) enchanting table + lapis + an enchantable item

Reachability is a breadth-first fixed point from the world's resources, so the recorded
producer of each item is a shortest derivation. Quantities are carried as expected yields
but do not gate reachability (one success is enough to continue a route).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from mirrorcraft.rules.loot import LootEvaluator
from mirrorcraft.rules.profile import WorldProfile
from mirrorcraft.rules.view import DataView, short_id

ENCHANTED = "#enchanted_item"
"""Virtual item: produced by the enchant transition, required by the enchanted_item trigger."""

TOOL_TIERS = (("wooden", 0), ("golden", 0), ("stone", 1), ("iron", 2), ("diamond", 3), ("netherite", 4))
TOOL_KINDS = ("pickaxe", "axe", "shovel", "hoe")
NEEDS_TAGS = (("needs_diamond_tool", 3), ("needs_iron_tool", 2), ("needs_stone_tool", 1))
STATION_OF = {"smelting": "furnace", "blasting": "blast_furnace", "smoking": "smoker"}
ENCHANTABLE_SUFFIXES = ("_pickaxe", "_axe", "_shovel", "_hoe", "_sword", "_helmet", "_chestplate", "_leggings", "_boots")
ENCHANTABLE_ITEMS = ("book", "bow", "crossbow", "fishing_rod", "trident")
FUEL_ITEMS = ("coal", "charcoal", "coal_block", "lava_bucket", "blaze_rod", "dried_kelp_block", "bamboo", "stick",
              "crafting_table", "bookshelf", "chest", "scaffolding")
FUEL_TAGS = ("logs_that_burn", "planks", "wooden_slabs", "wooden_stairs", "saplings", "wool", "carpets")
ENTITY_LOOT = {"sheep": "entities/sheep/white"}
"""Entities whose drops come from a variant table (a sheep's wool depends on its colour; the
variant table includes the base one). Validation summons white sheep to match."""


def entity_loot_table(entity: str) -> str:
    return ENTITY_LOOT.get(entity, f"entities/{entity}")


@dataclass(frozen=True)
class Transition:
    key: str
    skill: str
    source: str
    inputs: tuple[frozenset[str], ...] = ()
    outputs: tuple[tuple[str, float], ...] = ()
    tools: frozenset[str] | None = None
    """Owned-not-consumed requirement: any one of these items (None = nothing needed)."""
    stations: tuple[str, ...] = ()
    fuel: bool = False

    @property
    def output_items(self) -> frozenset[str]:
        return frozenset(i for i, n in self.outputs if n > 0)

    def signature(self) -> dict[str, Any]:
        """Comparable description (used to diff Vanilla and Mirror transitions)."""
        return {
            "skill": self.skill,
            "inputs": sorted(sorted(s) for s in self.inputs),
            "outputs": {i: n for i, n in self.outputs},
            "tools": sorted(self.tools) if self.tools is not None else None,
            "stations": list(self.stations),
            "fuel": self.fuel,
        }


def _tag(view: DataView, kind: str, name: str) -> frozenset[str]:
    try:
        return view.tag(kind, name)
    except KeyError:
        return frozenset()


def correct_tools(view: DataView, block: str) -> frozenset[str]:
    """Tools that harvest ``block`` with drops, from the view's mineable/needs tags."""
    out = set()
    for kind in TOOL_KINDS:
        if block not in _tag(view, "blocks", f"mineable/{kind}"):
            continue
        for material, tier in TOOL_TIERS:
            if any(tier < need and block in _tag(view, "blocks", tag) for tag, need in NEEDS_TAGS):
                continue
            item = f"{material}_{kind}"
            if item in view.items:
                out.add(item)
    return frozenset(out)


def fuel_items(view: DataView) -> frozenset[str]:
    out = {i for i in FUEL_ITEMS if i in view.items}
    for tag in FUEL_TAGS:
        out |= _tag(view, "items", tag)
    return frozenset(i for i in out if not i.startswith(("crimson_", "warped_")))


def enchantable_items(view: DataView) -> frozenset[str]:
    return frozenset(i for i in view.items if i.endswith(ENCHANTABLE_SUFFIXES) or i in ENCHANTABLE_ITEMS)


def build_transitions(view: DataView, world: WorldProfile) -> dict[str, Transition]:
    loot = LootEvaluator(view)
    block_info = view.vanilla.block_info
    out: dict[str, Transition] = {}

    def add(t: Transition) -> None:
        out[t.key] = t

    for block in world.blocks:
        drops = loot.evaluate(f"blocks/{block}")
        needs = block_info.get(block, {}).get("requires_tool", False)
        add(
            Transition(
                key=f"mine:{block}",
                skill="mine",
                source=f"loot_tables/blocks/{block}",
                outputs=tuple(sorted(drops.items())),
                tools=correct_tools(view, block) if needs else None,
            )
        )
    for entity in world.entities:
        table = entity_loot_table(entity)
        drops = loot.evaluate(table)
        add(Transition(key=f"attack:{entity}", skill="attack", source=f"loot_tables/{table}", outputs=tuple(sorted(drops.items()))))

    for rid in sorted(view.recipes):
        recipe = view.recipes[rid]
        kind = view.recipe_type(recipe)
        result = view.recipe_result(recipe)
        if result is None:
            continue
        item, count = result
        inputs = tuple(view.recipe_inputs(recipe))
        if kind in {"crafting_shaped", "crafting_shapeless"}:
            w, h = view.recipe_grid(recipe)
            stations = ("crafting_table",) if w > 2 or h > 2 else ()
            add(Transition(key=f"craft:{rid}", skill="craft_grid", source=f"recipes/{rid}", inputs=inputs,
                           outputs=((item, float(count)),), stations=stations))
        elif kind in STATION_OF:
            add(Transition(key=f"process:{rid}", skill="smelt", source=f"recipes/{rid}", inputs=inputs,
                           outputs=((item, float(count)),), stations=(STATION_OF[kind],), fuel=True))

    if world.experience:
        add(Transition(key="enchant", skill="enchant", source="enchanting_table", inputs=(frozenset({"lapis_lazuli"}),),
                       outputs=((ENCHANTED, 1.0),), tools=enchantable_items(view), stations=("enchanting_table",)))
    return out


@dataclass
class Reachability:
    transitions: dict[str, Transition]
    fuels: frozenset[str]
    start: frozenset[str]
    preference: dict[str, int] = field(default_factory=dict)
    """transition key -> rank for tie-breaking (world profile order: typical resources first)"""
    rounds: dict[str, int] = field(default_factory=dict)
    producer: dict[str, str] = field(default_factory=dict)
    enabled: dict[str, int] = field(default_factory=dict)
    """transition key -> round in which it first became enabled"""
    rare: set[str] = field(default_factory=set)
    """items only obtainable as rare drops (expected yield below the threshold)"""
    typical_fuels: frozenset[str] = frozenset()
    """fuels an agent normally uses; their sources count as on-route even if wood is quicker"""

    def has(self, item: str) -> bool:
        return item in self.rounds

    def _pref(self, key: str, depth: int = 0) -> int:
        """Typicality of a transition: world-profile order for resources, inherited by crafts
        from their most typical inputs (so oak planks come from oak logs, not birch)."""
        if key in self.preference:
            return self.preference[key]
        if not hasattr(self, "_pref_cache"):
            self._pref_cache: dict[str, int] = {}
        if key in self._pref_cache:
            return self._pref_cache[key]
        if depth > 12 or key not in self.transitions:
            return 10_000
        self._pref_cache[key] = 10_000  # cycle guard
        best = 10_000
        for options in self._requirements(self.transitions[key]):
            reached = [o for o in options if o in self.producer]
            if reached:
                best = min(best, min(self._pref(self.producer[o], depth + 1) for o in reached))
        self._pref_cache[key] = best
        return best

    def _rank(self, item: str) -> tuple[int, int, str]:
        key = self.producer.get(item, "")
        return (self.rounds[item], self._pref(key) if key else 10_000, item)

    def _best(self, options: Iterable[str]) -> str | None:
        found = [o for o in options if o in self.rounds]
        return min(found, key=self._rank) if found else None

    def _requirements(self, t: Transition) -> list[frozenset[str]]:
        reqs = list(t.inputs)
        if t.tools is not None:
            reqs.append(t.tools)
        reqs += [frozenset({s}) for s in t.stations]
        if t.fuel:
            reqs.append(self.fuels)
        return reqs

    def route(self, targets: Iterable[str]) -> list[str]:
        """Transition keys of one shortest derivation of any target, in execution order."""
        best = self._best(targets)
        if best is None:
            return []
        seen: set[str] = set()

        def need(item: str) -> None:
            key = self.producer.get(item)
            if key is None or key in seen:
                return
            seen.add(key)
            for options in self._requirements(self.transitions[key]):
                pick = self._best(options)
                if pick:
                    need(pick)

        need(best)
        return sorted(seen, key=lambda k: (self.enabled.get(k, 0), self._pref(k), k))

    def route_set(self, targets: Iterable[str]) -> set[str]:
        """Every transition on some shortest derivation of the earliest-reachable targets.

        Used for relevance: a rule change is encountered by an agent following any of these
        equally short routes, not only the one :meth:`route` happens to print.
        """
        found = [t for t in targets if t in self.rounds]
        if not found:
            return set()
        first = min(self.rounds[t] for t in found)
        out: set[str] = set()
        stack = [t for t in found if self.rounds[t] == first]
        visited: set[str] = set()
        while stack:
            item = stack.pop()
            if item in visited:
                continue
            visited.add(item)
            r_item = self.rounds.get(item)
            if r_item is None or item in self.start:
                continue
            for key, t in self.transitions.items():
                if item not in t.output_items or self.enabled.get(key) != r_item:
                    continue
                if item not in self.rare and any(n < RARE_YIELD for i, n in t.outputs if i == item):
                    continue
                out.add(key)
                for options in self._requirements(t):
                    reached = [o for o in options if o in self.rounds]
                    if reached:
                        low = min(self.rounds[o] for o in reached)
                        stack.extend(o for o in reached if self.rounds[o] == low)
                        if options is self.fuels:
                            stack.extend(o for o in reached if o in self.typical_fuels)
        return out


RARE_YIELD = 0.2
"""Outputs with a lower expected yield per action only count when nothing else produces the item."""


def reach(view: DataView, world: WorldProfile, transitions: dict[str, Transition] | None = None) -> Reachability:
    transitions = transitions if transitions is not None else build_transitions(view, world)
    fuels = fuel_items(view)
    preference = {f"mine:{b}": i for i, b in enumerate(world.blocks)}
    preference.update({f"attack:{e}": 1000 + i for i, e in enumerate(world.entities)})
    r = Reachability(transitions, fuels, frozenset(world.start_items), preference, typical_fuels=frozenset(world.typical_fuels))
    for item in world.start_items:
        r.rounds[item] = 0
    order = sorted(transitions.values(), key=lambda t: (preference.get(t.key, 10_000), t.key))

    def run(min_yield: float) -> None:
        rnd = max(r.rounds.values(), default=0)
        while True:
            rnd += 1
            have = set(r.rounds)
            fuel_ok = any(f in have for f in fuels)
            newly: list[tuple[str, str]] = []
            for t in order:
                if any(not (slot & have) for slot in t.inputs):
                    continue
                if t.tools is not None and not (t.tools & have):
                    continue
                if any(s not in have for s in t.stations):
                    continue
                if t.fuel and not fuel_ok:
                    continue
                r.enabled.setdefault(t.key, rnd)
                newly += [(i, t.key) for i, n in t.outputs if n >= min_yield and i not in have]
            added = False
            for item, key in newly:
                if item not in r.rounds:
                    r.rounds[item] = rnd
                    r.producer[item] = key
                    added = True
            if not added:
                return

    run(RARE_YIELD)
    common = set(r.rounds)
    run(1e-9)
    r.rare = set(r.rounds) - common
    return r


# ---------------------------------------------------------------------------- milestones


@dataclass(frozen=True)
class MilestoneCheck:
    id: str
    reachable: bool
    targets: tuple[tuple[str, ...], ...]
    """Per required clause: the items, any of which completes it."""
    route: tuple[str, ...]
    route_set: frozenset[str] = frozenset()
    unknown_triggers: tuple[str, ...] = ()


def _predicate_items(view: DataView, pred: dict[str, Any]) -> set[str]:
    items = {short_id(i) for i in pred.get("items", [])}
    if "tag" in pred:
        items |= _tag(view, "items", pred["tag"])
    return items


def milestone_targets(view: DataView, advancement: str) -> tuple[list[list[str]], list[str]]:
    """Clauses of target items for an advancement (AND of ORs) and any unsupported triggers."""
    adv = view.advancements.get(short_id(advancement))
    if adv is None:
        raise KeyError(f"unknown advancement {advancement!r}")
    criteria = adv.get("criteria", {})
    requirements = adv.get("requirements") or [[name] for name in criteria]
    unknown: list[str] = []
    per_criterion: dict[str, set[str] | None] = {}
    for name, crit in criteria.items():
        trigger = short_id(str(crit.get("trigger", "")))
        if trigger == "inventory_changed":
            preds = (crit.get("conditions") or {}).get("items") or []
            # every predicate must be met; we take the union as "any of" per predicate and
            # require the hardest (first) one, which is exact for the single-predicate case
            sets = [_predicate_items(view, p) for p in preds] or [set()]
            per_criterion[name] = sets[0]
        elif trigger == "enchanted_item":
            per_criterion[name] = {ENCHANTED}
        else:
            per_criterion[name] = None
            unknown.append(trigger)
    clauses = []
    for clause in requirements:
        items: set[str] = set()
        for name in clause:
            got = per_criterion.get(name)
            if got is None:
                items.add(f"#unknown:{name}")
            else:
                items |= got
        clauses.append(sorted(items))
    return clauses, unknown


def check_milestone(view: DataView, r: Reachability, advancement: str) -> MilestoneCheck:
    clauses, unknown = milestone_targets(view, advancement)
    ok = True
    route: list[str] = []
    route_set: set[str] = set()
    for clause in clauses:
        known = [i for i in clause if not i.startswith("#unknown:")]
        if any(i.startswith("#unknown:") for i in clause):
            continue  # unsupported trigger: assume reachable, reported separately
        if not any(r.has(i) for i in known):
            ok = False
            continue
        for key in r.route(known):
            if key not in route:
                route.append(key)
        route_set |= r.route_set(known)
    return MilestoneCheck(
        advancement, ok, tuple(tuple(c) for c in clauses), tuple(route), frozenset(route_set), tuple(unknown)
    )


@dataclass
class WorldGraph:
    """A view + world profile with its transitions and reachability computed once."""

    view: DataView
    world: WorldProfile

    @cached_property
    def transitions(self) -> dict[str, Transition]:
        return build_transitions(self.view, self.world)

    @cached_property
    def reachability(self) -> Reachability:
        return reach(self.view, self.world, self.transitions)

    @cached_property
    def _milestones(self) -> dict[str, MilestoneCheck]:
        return {}

    def milestone(self, advancement: str) -> MilestoneCheck:
        if advancement not in self._milestones:
            self._milestones[advancement] = check_milestone(self.view, self.reachability, advancement)
        return self._milestones[advancement]
