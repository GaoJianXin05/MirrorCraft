"""Predicted outcomes of one body action, and how a server result is judged against them.

A prediction comes from the same data the static analyzer reads (a :class:`DataView` of vanilla
data plus a compiled pack), so comparing it with what the server did checks the analyzer, the
compiled pack and the body together:

- ``status``: the statuses the body may report (``ok``, ``needs_tool``, ``no_result``);
- ``produced``: ``{item: (fewest, most)}``; nothing else may appear, items with ``fewest > 0``
  must appear (loot is random, so ranges come from :meth:`LootEvaluator.bounds`);
- ``consumed``: exact consumption of the listed items (fuel is never listed).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from mirrorcraft.env.types import ActionResult
from mirrorcraft.rules.crafting import Grid, grid_items, match_cooking, match_grid
from mirrorcraft.rules.graph import correct_tools, entity_loot_table
from mirrorcraft.rules.loot import LootEvaluator
from mirrorcraft.rules.view import DataView


class Outcome(BaseModel):
    status: list[str] = Field(default_factory=lambda: ["ok"])
    produced: dict[str, tuple[int, int]] = Field(default_factory=dict)
    consumed: dict[str, int] = Field(default_factory=dict)
    consumed_exact: bool = False
    """True: nothing besides ``consumed`` may be used up (crafting)."""
    recipes: list[str] = Field(default_factory=list)
    """Recipes that match the input (several with different results: ambiguous)."""
    note: str = ""

    @property
    def exact(self) -> bool:
        return all(lo == hi for lo, hi in self.produced.values())

    def text(self) -> str:
        if self.status != ["ok"]:
            return "/".join(self.status)
        if not self.produced:
            return "ok, nothing"
        parts = [f"{lo}" if lo == hi else f"{lo}-{hi}" for lo, hi in self.produced.values()]
        return "ok, " + ", ".join(f"{p} {k}" for p, k in zip(parts, self.produced))

    def check(self, result: ActionResult) -> list[str]:
        """Problems with ``result`` under this prediction (empty: the server agrees)."""
        problems = []
        if result.status not in self.status:
            problems.append(f"status {result.status!r}, predicted {'/'.join(self.status)}")
            return problems
        if result.status != "ok":
            if result.produced:
                problems.append(f"produced {result.produced} although the action failed")
            return problems
        for item, n in sorted(result.produced.items()):
            if item not in self.produced:
                problems.append(f"produced {n} {item}, not predicted")
            else:
                lo, hi = self.produced[item]
                if not lo <= n <= hi:
                    problems.append(f"produced {n} {item}, predicted {lo}-{hi}" if lo != hi else f"produced {n} {item}, predicted {lo}")
        for item, (lo, _hi) in sorted(self.produced.items()):
            if lo > 0 and item not in result.produced:
                problems.append(f"no {item}, predicted at least {lo}")
        for item, n in sorted(self.consumed.items()):
            if result.consumed.get(item, 0) != n:
                problems.append(f"consumed {result.consumed.get(item, 0)} {item}, predicted {n}")
        if self.consumed_exact:
            extra = sorted(set(result.consumed) - set(self.consumed))
            if extra:
                problems.append(f"also consumed {', '.join(extra)}")
        return problems

    def same_as(self, other: Outcome) -> bool:
        return (self.status, self.produced) == (other.status, other.produced)

    def range(self, item: str) -> tuple[int, int]:
        """How many ``item`` an ``ok`` result may hold (absent items: exactly none)."""
        return self.produced.get(item, (0, 0))

    def separates(self, other: Outcome) -> bool:
        """True when no single server result satisfies both predictions, so one observation
        tells the worlds apart (random drops that may or may not appear do not count)."""
        if not set(self.status) & set(other.status):
            return True
        if "ok" not in self.status or "ok" not in other.status:
            return False
        for item in set(self.produced) | set(other.produced):
            (a, b), (c, d) = self.range(item), other.range(item)
            if b < c or d < a:
                return True
        return False


def signature(result: ActionResult, prediction: Outcome) -> dict[str, Any]:
    """What two worlds must agree on when an action is unchanged: the status, every item the
    prediction guarantees (with its count where the prediction is exact) and anything it did not
    predict at all. Optional random drops (fewest 0) are left out: their presence is chance."""
    counts: dict[str, Any] = {}
    for k, n in sorted(result.produced.items()):
        lo, hi = prediction.produced.get(k, (None, None))
        if lo is None:
            counts[k] = n
        elif lo > 0:
            counts[k] = n if lo == hi else "any"
    return {"status": result.status, "produced": counts, "consumed": dict(sorted(result.consumed.items()))}


# ---------------------------------------------------------------------------- predictions


Skill = Literal["mine", "attack", "craft_grid", "smelt"]


def predict_mine(view: DataView, block: str, tool: str | None) -> Outcome:
    info = view.vanilla.block_info.get(block, {})
    if info.get("requires_tool") and (tool is None or tool not in correct_tools(view, block)):
        return Outcome(status=["needs_tool"], note=f"{tool or 'no tool'} cannot harvest {block}")
    return Outcome(produced=LootEvaluator(view).bounds(f"blocks/{block}"))


def predict_attack(view: DataView, entity: str) -> Outcome:
    return Outcome(produced=LootEvaluator(view).bounds(entity_loot_table(entity)))


def predict_craft(view: DataView, grid: Grid, station: str) -> Outcome:
    matches = match_grid(view, grid, station)
    used = grid_items(grid)
    if not matches:
        return Outcome(status=["no_result"], recipes=[], note="no recipe accepts this grid")
    results = sorted({(m.item, m.count) for m in matches})
    produced: dict[str, tuple[int, int]] = {}
    for item, count in results:
        lo, hi = produced.get(item, (count, count))
        produced[item] = (min(lo, count), max(hi, count)) if len(results) == 1 else (0, max(hi, count))
    note = f"ambiguous: {', '.join(m.recipe for m in matches)}" if len(results) > 1 else ""
    return Outcome(produced=produced, consumed=used, consumed_exact=True, recipes=[m.recipe for m in matches], note=note)


def predict_smelt(view: DataView, station: str, item: str, count: int = 1) -> Outcome:
    matches = match_cooking(view, station, item)
    if not matches:
        return Outcome(status=["no_result"], note=f"no {station} recipe accepts {item}")
    results = sorted({(m.item, m.count) for m in matches})
    produced = {i: (c * count, c * count) for i, c in results} if len(results) == 1 else {i: (0, c * count) for i, c in results}
    note = f"ambiguous: {', '.join(m.recipe for m in matches)}" if len(results) > 1 else ""
    return Outcome(produced=produced, consumed={item: count}, recipes=[m.recipe for m in matches], note=note)


def predict(view: DataView, skill: str, args: dict[str, Any], tool: str | None = None) -> Outcome:
    if skill == "mine":
        return predict_mine(view, str(args["block"]), tool)
    if skill == "attack":
        return predict_attack(view, str(args["target"]))
    if skill == "craft_grid":
        return predict_craft(view, args["grid"], str(args.get("station", "crafting_table")))
    if skill == "smelt":
        return predict_smelt(view, str(args.get("station", "furnace")), str(args["input"]), int(args.get("count", 1)))
    raise ValueError(f"no prediction for skill {skill!r}")
