"""Executable routes: complete a task with scripted body actions, on a server or in simulation.

The runner reads the tech graph of the world it plays (Vanilla, or Vanilla plus a Mirror pack)
and works backwards from each milestone's target item: to obtain an item it runs the transition
that first produces it, after obtaining that transition's inputs, tool, station and fuel. It
re-reads the real inventory after every action, so random drops, a rule the graph got wrong or a
body failure show up as a stalled or failed route rather than a wrong success.

Blocks and entities from the world profile are placed next to the player by the world (standing
in for a generated map); every other step is an ordinary body action whose outcome the server
decides. :class:`SimWorld` plays the same actions against the static predictions, which gives
route lengths without a server and lets the runner itself be tested.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from mirrorcraft.core.config import ValidationConfig
from mirrorcraft.env.types import ActionResult
from mirrorcraft.rules.crafting import grid_items, grid_station, recipe_grid
from mirrorcraft.rules.graph import ENCHANTED, STATION_OF, Transition, WorldGraph, correct_tools, milestone_targets
from mirrorcraft.rules.loot import LootEvaluator
from mirrorcraft.tasks import TaskSpec
from mirrorcraft.validate.outcome import Outcome, predict

BURN = {"coal": 8, "charcoal": 8, "coal_block": 80, "blaze_rod": 12, "lava_bucket": 100, "dried_kelp_block": 20,
        "stick": 0.5, "bamboo": 0.25, "scaffolding": 0.25}
"""Items smelted per fuel item; anything else burnable (logs, planks, ...) smelts 1.5."""

"""The body's per-action count limits (see ``mirrorcraft env skills``)."""


class RouteFailed(Exception):
    pass


class RouteWorld(Protocol):
    def inventory(self) -> dict[str, int]: ...

    def act(self, skill: str, args: dict[str, Any]) -> ActionResult: ...

    def provide(self, kind: Literal["block", "entity"], name: str, n: int) -> int:
        """Place up to ``n`` blocks or entities next to the player; returns how many."""
        ...

    def home(self) -> None:
        """Bring the player back to where stations and resources are placed."""
        ...


@dataclass
class RouteResult:
    task: str
    world: str = ""
    finished: bool = False
    """The runner obtained every milestone's target (the server's judgement is separate)."""
    milestones: dict[str, bool] = field(default_factory=dict)
    """Server-verified (or, in simulation, runner-reached) milestones."""
    actions: int = 0
    budget: int | None = None
    steps: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def solved(self) -> bool:
        return self.finished and all(self.milestones.values()) and self.error is None

    def to_dict(self) -> dict[str, Any]:
        return {"task": self.task, "world": self.world, "solved": self.solved, "finished": self.finished,
                "milestones": self.milestones, "actions": self.actions, "budget": self.budget,
                "error": self.error, "steps": self.steps}


class RouteRunner:
    def __init__(self, graph: WorldGraph, world: RouteWorld, settings: ValidationConfig | None = None) -> None:
        self.settings = settings or ValidationConfig()
        self.g = graph
        self.view = graph.view
        self.r = graph.reachability
        self.world = world
        self.max_actions = self.settings.max_route_actions
        self.stations: set[str] = set()
        self.enchanted = 0
        self.actions = 0
        self.steps: list[str] = []
        self.inv: dict[str, int] = world.inventory()

    # ------------------------------------------------------------------ bookkeeping

    def count(self, item: str) -> int:
        return self.enchanted if item == ENCHANTED else self.inv.get(item, 0)

    def act(self, skill: str, args: dict[str, Any]) -> ActionResult:
        if self.actions >= self.max_actions:
            raise RouteFailed(f"stopped after {self.actions} actions")
        res = self.world.act(skill, args)
        self.actions += 1
        self.steps.append(res.summary())
        self.inv = self.world.inventory()
        return res

    def _pick(self, options: frozenset[str]) -> str | None:
        owned = [o for o in options if self.count(o) > 0]
        if owned:
            return max(sorted(owned), key=self.count)
        return self.r._best(options)

    # ------------------------------------------------------------------ obtaining

    def obtain(self, item: str, n: int = 1, depth: int = 0) -> None:
        if depth > 16:
            raise RouteFailed(f"the route to {item} is too deep")
        stalls = 0
        while self.count(item) < n:
            key = self.r.producer.get(item)
            if key is None:
                raise RouteFailed(f"nothing in this world produces {item}")
            t = self.g.transitions[key]
            before = self.count(item)
            self.run(t, item, n - before, depth)
            if self.count(item) > before:
                stalls = 0
                continue
            # loot is random (a cow may drop no leather), so only a long run of empty actions
            # means the producer is broken
            stalls += 1
            share = dict(t.outputs).get(item, 1.0)
            s = self.settings
            if stalls >= min(s.route_max_stalls, math.ceil(s.route_patience / min(max(share, 0.05), 1.0))):
                last = self.steps[-1] if self.steps else "no action"
                raise RouteFailed(f"{key} did not produce {item} in {stalls} tries running ({last})")

    def gather(self, needs: dict[str, int], depth: int) -> None:
        """Hold every item in ``needs`` at once (obtaining one may use up another)."""
        for _ in range(4):
            for item, k in needs.items():
                self.obtain(item, k, depth + 1)
            if all(self.count(i) >= k for i, k in needs.items()):
                return
        raise RouteFailed(f"could not hold {needs} at the same time")

    def need_tool(self, t: Transition, depth: int) -> None:
        if t.tools is None or any(self.count(x) > 0 for x in t.tools):
            return
        best = self.r._best(t.tools)
        if best is None:
            raise RouteFailed(f"{t.key} needs one of {sorted(t.tools)}, none reachable")
        self.obtain(best, 1, depth + 1)

    def need_station(self, name: str, depth: int) -> None:
        if name in self.stations:
            return
        self.obtain(name, 1, depth + 1)
        self.world.home()
        res = self.act("place", {"block": name})
        if not res.ok:
            raise RouteFailed(f"could not place {name}: {res.message}")
        self.stations.add(name)

    def fuel_for(self, items: int, exclude: str) -> dict[str, int]:
        owned = [f for f in self.r.fuels if f != exclude and self.count(f) > 0]
        typical = [f for f in self.g.world.typical_fuels if f in self.r.rounds and f != exclude]
        fuel = max(owned, key=lambda f: self.count(f) * BURN.get(f, 1.5)) if owned else (typical[0] if typical else self.r._best(self.r.fuels - {exclude}))
        if fuel is None:
            raise RouteFailed("no fuel is reachable")
        return {fuel: max(1, math.ceil(items / BURN.get(fuel, 1.5)))}

    def run(self, t: Transition, item: str, missing: int, depth: int) -> None:
        share = dict(t.outputs).get(item, 1.0) or 1.0
        batch = max(1, min(self.settings.route_batch.get(t.skill, 1), math.ceil(missing / share)))
        if t.skill == "mine":
            self.need_tool(t, depth)
            block = t.key.split(":", 1)[1]
            self.world.home()
            placed = self.world.provide("block", block, batch)
            self.act("mine", {"block": block, "count": max(1, placed)})
        elif t.skill == "attack":
            entity = t.key.split(":", 1)[1]
            self.world.home()
            placed = self.world.provide("entity", entity, batch)
            self.act("attack", {"target": entity, "count": max(1, placed)})
        elif t.skill == "craft_grid":
            recipe = self.view.recipes[t.source.removeprefix("recipes/")]
            slots = self.view.recipe_inputs(recipe)
            picks = {s: self._pick(s) for s in slots}
            if any(v is None for v in picks.values()):
                raise RouteFailed(f"{t.key}: an ingredient is unreachable")
            grid = recipe_grid(self.view, recipe, picks)  # type: ignore[arg-type]
            station = grid_station(grid)
            if station == "crafting_table":  # first: making the table may use up the inputs
                self.need_station("crafting_table", depth)
            self.gather(grid_items(grid), depth)
            self.world.home()
            self.act("craft_grid", {"station": station, "grid": grid})
        elif t.skill == "smelt":
            recipe = self.view.recipes[t.source.removeprefix("recipes/")]
            station = t.stations[0] if t.stations else "furnace"
            if station not in {"furnace", "blast_furnace", "smoker"}:
                raise RouteFailed(f"{t.key}: the body cannot use a {station}")
            source = self._pick(self.view.ingredient_options(recipe.get("ingredient")))
            if source is None:
                raise RouteFailed(f"{t.key}: its input is unreachable")
            self.need_station(station, depth)
            needs = {source: batch, **self.fuel_for(batch, exclude=source)}
            self.gather(needs, depth)
            self.world.home()
            self.act("smelt", {"input": source, "station": station, "count": batch})
        elif t.skill == "enchant":
            target = self._pick(t.tools) if t.tools else None
            if target is None:
                raise RouteFailed("nothing enchantable is reachable")
            self.need_station("enchanting_table", depth)
            self.gather({target: 1, "lapis_lazuli": 1}, depth)
            self.world.home()
            res = self.act("enchant", {"item": target, "option": "lowest"})
            if res.ok:
                self.enchanted += 1
        else:
            raise RouteFailed(f"{t.key}: unsupported skill {t.skill}")

    # ------------------------------------------------------------------ tasks

    def run_task(self, task: TaskSpec) -> RouteResult:
        result = RouteResult(task=task.id, budget=task.budget)
        try:
            for milestone in task.milestones:
                clauses, _unknown = milestone_targets(self.view, milestone)
                for clause in clauses:
                    known = [i for i in clause if not i.startswith("#unknown:")]
                    if not known or any(self.count(i) > 0 for i in known):
                        continue
                    best = self.r._best(known)
                    if best is None:
                        raise RouteFailed(f"{milestone}: none of {known[:4]} is reachable")
                    self.obtain(best, 1)
                result.milestones[milestone] = True
            result.finished = True
        except RouteFailed as exc:
            result.error = str(exc)
        result.actions = self.actions
        result.steps = list(self.steps)
        return result


# ---------------------------------------------------------------------------- simulation


class SimWorld:
    """A :class:`RouteWorld` without a server: every action has its predicted outcome, with
    random drops at their expected count (rounded)."""

    def __init__(self, graph: WorldGraph) -> None:
        self.view = graph.view
        self.inv: Counter[str] = Counter()
        self.placed: set[str] = set()
        self.loot = LootEvaluator(self.view)

    def inventory(self) -> dict[str, int]:
        return {k: v for k, v in self.inv.items() if v > 0}

    def home(self) -> None:
        pass

    def provide(self, kind: Literal["block", "entity"], name: str, n: int) -> int:
        return n

    def _typical(self, outcome: Outcome, table: str, times: int) -> dict[str, int]:
        expected = self.loot.evaluate(table)
        out = {}
        for item, (lo, hi) in outcome.produced.items():
            n = min(hi, max(lo, round(expected.get(item, lo))))
            if n:
                out[item] = n * times
        return out

    def _result(self, skill: str, args: dict[str, Any], status: str = "ok", message: str = "",
                produced: dict[str, int] | None = None, consumed: dict[str, int] | None = None) -> ActionResult:
        for k, v in (consumed or {}).items():
            self.inv[k] -= v
        for k, v in (produced or {}).items():
            self.inv[k] += v
        return ActionResult(skill=skill, args=args, status=status, message=message,
                            produced=produced or {}, consumed=consumed or {})

    def act(self, skill: str, args: dict[str, Any]) -> ActionResult:
        if skill == "mine":
            block = args["block"]
            tool = next((i for i in sorted(correct_tools(self.view, block)) if self.inv[i] > 0), None)
            outcome = predict(self.view, "mine", args, tool)
            if outcome.status != ["ok"]:
                return self._result(skill, args, outcome.status[0], outcome.note)
            return self._result(skill, args, produced=self._typical(outcome, f"blocks/{block}", int(args.get("count", 1))))
        if skill == "attack":
            from mirrorcraft.rules.graph import entity_loot_table

            outcome = predict(self.view, "attack", args)
            table = entity_loot_table(args["target"])
            return self._result(skill, args, produced=self._typical(outcome, table, int(args.get("count", 1))))
        if skill == "place":
            if self.inv[args["block"]] < 1:
                return self._result(skill, args, "missing_input")
            self.placed.add(args["block"])
            return self._result(skill, args, consumed={args["block"]: 1})
        if skill == "craft_grid":
            used = grid_items(args["grid"])
            if any(self.inv[k] < v for k, v in used.items()):
                return self._result(skill, args, "missing_input")
            if args["station"] == "crafting_table" and "crafting_table" not in self.placed:
                return self._result(skill, args, "station_unreachable")
            outcome = predict(self.view, skill, args)
            if outcome.status != ["ok"]:
                return self._result(skill, args, outcome.status[0], outcome.note)
            produced = {k: hi for k, (_lo, hi) in outcome.produced.items()}
            return self._result(skill, args, produced=produced, consumed=used)
        if skill == "smelt":
            item, station, count = args["input"], args.get("station", "furnace"), int(args.get("count", 1))
            if station not in self.placed:
                return self._result(skill, args, "station_unreachable")
            if self.inv[item] < count:
                return self._result(skill, args, "missing_input")
            fuel = next((f for f in sorted(self.inv) if f != item and self.inv[f] > 0 and
                         f in _fuels(self.view)), None)
            if fuel is None:
                return self._result(skill, args, "no_fuel")
            outcome = predict(self.view, skill, args)
            if outcome.status != ["ok"]:
                return self._result(skill, args, outcome.status[0], outcome.note)
            burn = min(self.inv[fuel], max(1, math.ceil(count / BURN.get(fuel, 1.5))))
            produced = {k: hi for k, (_lo, hi) in outcome.produced.items()}
            return self._result(skill, args, produced=produced, consumed={item: count, fuel: burn})
        if skill == "enchant":
            if "enchanting_table" not in self.placed:
                return self._result(skill, args, "station_unreachable")
            if self.inv["lapis_lazuli"] < 1 or self.inv[args["item"]] < 1:
                return self._result(skill, args, "missing_input")
            return self._result(skill, args, consumed={"lapis_lazuli": 1})
        return self._result(skill, args, "invalid_args", f"the simulation has no {skill}")


def _fuels(view: Any) -> frozenset[str]:
    from mirrorcraft.rules.graph import fuel_items

    cached = view.__dict__.get("_fuel_items")
    if cached is None:
        cached = view.__dict__["_fuel_items"] = fuel_items(view)
    return cached


def simulate(graph: WorldGraph, task: TaskSpec, settings: ValidationConfig | None = None) -> RouteResult:
    """Run a task's route in :class:`SimWorld` (no server)."""
    runner = RouteRunner(graph, SimWorld(graph), settings)
    result = runner.run_task(task)
    result.world = "simulation"
    return result


__all__ = ["RouteFailed", "RouteResult", "RouteRunner", "RouteWorld", "STATION_OF", "SimWorld", "simulate"]
