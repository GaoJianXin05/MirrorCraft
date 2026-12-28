"""Probes: single body actions that exercise one rule, with a prediction for each world.

Two kinds, built from a Mirror's static report:

- ``changed``: every action the pack changes, performed the way an agent that knows Vanilla
  would perform it (the usual tool, the usual grid, the usual furnace input). Each world's
  server result must match that world's prediction, and where the analyzer says the change is
  observable, the two server results must differ.
- ``control``: actions on the selected tasks' Vanilla routes that the pack does not touch. Both
  worlds must give the same result: the paper's paired check that an action sequence avoiding
  the changed rules cannot tell the worlds apart.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from mirrorcraft.core.config import ValidationConfig
from mirrorcraft.rules.analyze import StaticReport
from mirrorcraft.rules.crafting import grid_items, grid_station, recipe_grid
from mirrorcraft.rules.graph import Transition, WorldGraph
from mirrorcraft.tasks import TaskSpec
from mirrorcraft.validate.outcome import Outcome, predict



class Probe(BaseModel):
    id: str
    purpose: Literal["changed", "control"]
    key: str
    """The tech-graph transition the action exercises (``mine:iron_ore``, ``craft:stick``)."""
    skill: str
    args: dict[str, Any]
    tool: str | None = None
    give: dict[str, int] = Field(default_factory=dict)
    block: str | None = None
    """Placed next to the player before the action."""
    entity: str | None = None
    """Summoned next to the player before the action."""
    station: str | None = None
    """Placed next to the player before the action (crafting_table, furnace, ...)."""
    vanilla: Outcome
    mirror: Outcome
    observable: bool = False
    """The analyzer's claim: an agent repeating the Vanilla action notices the change."""

    @property
    def discriminating(self) -> bool:
        """One server observation is enough to tell the two worlds apart."""
        return self.vanilla.separates(self.mirror)

    def label(self) -> str:
        if self.skill == "mine":
            return f"mine {self.block}" + (f" with {self.tool}" if self.tool else " by hand")
        if self.skill == "attack":
            return f"attack {self.entity}"
        if self.skill == "smelt":
            return f"{self.args['station']}: {self.args['input']}"
        if self.skill == "craft_grid":
            rows = ["|".join(c or "." for c in row) for row in self.args["grid"]]
            return f"craft [{' / '.join(rows)}]"
        return f"{self.skill} {self.args}"

    def setup_key(self) -> str:
        """Identity of what is done (not of what is predicted): shared by every world."""
        return self.id


def _probe_id(key: str, action: dict[str, Any]) -> str:
    text = json.dumps([key, action], sort_keys=True)
    return f"{key}@{hashlib.sha256(text.encode()).hexdigest()[:8]}"


def action_for(t: Transition, graph: WorldGraph, settings: ValidationConfig | None = None) -> dict[str, Any] | None:
    """How an agent performs transition ``t`` with the most typical items of ``graph``."""
    s = settings or ValidationConfig()
    view = graph.view
    r = graph.reachability

    def pick(options: frozenset[str]) -> str | None:
        return r._best(options) or (min(options) if options else None)

    if t.skill == "mine":
        block = t.key.split(":", 1)[1]
        tool = pick(t.tools) if t.tools is not None else None
        return {"skill": "mine", "args": {"block": block, "count": 1}, "tool": tool,
                "give": {tool: 1} if tool else {}, "block": block}
    if t.skill == "attack":
        entity = t.key.split(":", 1)[1]
        return {"skill": "attack", "args": {"target": entity, "count": 1}, "give": {s.probe_weapon: 1}, "entity": entity}
    rid = t.source.removeprefix("recipes/")
    recipe = view.recipes.get(rid)
    if recipe is None:
        return None
    if t.skill == "craft_grid":
        slots = view.recipe_inputs(recipe)
        picks = {s: pick(s) for s in slots}
        if not slots or any(v is None for v in picks.values()):
            return None
        grid = recipe_grid(view, recipe, picks)  # type: ignore[arg-type]
        station = grid_station(grid)
        return {"skill": "craft_grid", "args": {"station": station, "grid": grid}, "give": grid_items(grid),
                "station": "crafting_table" if station == "crafting_table" else None}
    if t.skill == "smelt":
        item = pick(view.ingredient_options(recipe.get("ingredient")))
        station = t.stations[0] if t.stations else "furnace"
        if item is None or station not in {"furnace", "blast_furnace", "smoker"}:
            return None
        return {"skill": "smelt", "args": {"input": item, "station": station, "count": 1},
                "give": {item: 1, s.probe_fuel: 1}, "station": station}
    return None  # enchanting is not data-driven in 1.19


def make_probe(purpose: str, key: str, action: dict[str, Any], vanilla: WorldGraph, mirror: WorldGraph,
               observable: bool = False) -> Probe:
    tool = action.get("tool")
    return Probe(
        id=_probe_id(key, action), purpose=purpose, key=key, observable=observable,  # type: ignore[arg-type]
        vanilla=predict(vanilla.view, action["skill"], action["args"], tool),
        mirror=predict(mirror.view, action["skill"], action["args"], tool),
        **action,
    )


def route_keys(graph: WorldGraph, tasks: list[TaskSpec]) -> list[str]:
    """Transitions on the tasks' typical routes, in execution order, without repeats."""
    out: list[str] = []
    for task in tasks:
        for milestone in task.milestones:
            for key in graph.milestone(milestone).route:
                if key not in out:
                    out.append(key)
    return out


def build_probes(vanilla: WorldGraph, mirror: WorldGraph, report: StaticReport, tasks: list[TaskSpec],
                 settings: ValidationConfig | None = None) -> list[Probe]:
    """Changed-action probes for every change in ``report`` plus up to ``settings.controls`` controls."""
    settings = settings or ValidationConfig()
    controls = settings.controls
    probes: dict[str, Probe] = {}
    changed = {c.key for c in report.changes}
    for c in report.changes:
        t_v, t_m = vanilla.transitions.get(c.key), mirror.transitions.get(c.key)
        base, graph = (t_v, vanilla) if t_v is not None else (t_m, mirror)
        action = action_for(base, graph, settings) if base is not None else None
        if action is None:
            continue
        p = make_probe("changed", c.key, action, vanilla, mirror, observable=c.observable)
        probes.setdefault(p.id, p)

    candidates = []
    for key in route_keys(vanilla, tasks):
        t = vanilla.transitions.get(key)
        if key in changed or t is None:
            continue
        action = action_for(t, vanilla, settings)
        if action is None:
            continue
        p = make_probe("control", key, action, vanilla, mirror)
        if not p.vanilla.same_as(p.mirror):  # untouched by id, changed through a tag or a competing recipe
            continue
        candidates.append(p)
    # one of each skill first, exact outcomes first, then route order
    candidates.sort(key=lambda p: not p.vanilla.exact)
    chosen: list[Probe] = []
    for skill in ("mine", "craft_grid", "smelt", "attack"):
        hit = next((p for p in candidates if p.skill == skill), None)
        if hit is not None and len(chosen) < controls:
            chosen.append(hit)
    for p in candidates:
        if len(chosen) >= controls:
            break
        if p not in chosen:
            chosen.append(p)
    for p in chosen:
        probes.setdefault(p.id, p)
    return list(probes.values())
