"""What a loot table drops under ordinary agent play.

The body breaks blocks with a plain correct tool and kills mobs by hand or weapon: no Silk
Touch, no Fortune or Looting, killed by the player. This module evaluates loot tables (vanilla
or Mirror) under exactly those assumptions and returns expected item counts, so the analyzer
can compare what an action yields in two worlds.

Unknown conditions count as "possible" (true) and unknown count functions leave the count
unchanged: the analysis over-approximates reachability rather than wrongly rejecting a pack.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mirrorcraft.rules.view import DataView

TOOL_SUFFIXES = ("_pickaxe", "_axe", "_shovel", "_hoe", "_sword")


@dataclass(frozen=True)
class LootContext:
    silk_touch: bool = False
    killed_by_player: bool = True
    on_fire: bool = False


def _short(ns_id: str) -> str:
    return ns_id[10:] if ns_id.startswith("minecraft:") else ns_id


def _number(spec: Any, default: float = 1.0) -> float:
    """Expected value of a number provider (constant, uniform, binomial)."""
    if isinstance(spec, (int, float)):
        return float(spec)
    if isinstance(spec, dict):
        kind = _short(str(spec.get("type", "")))
        if kind in {"uniform", ""} and "min" in spec and "max" in spec:
            return (_number(spec["min"]) + _number(spec["max"])) / 2
        if kind == "binomial":
            return _number(spec.get("n"), 0) * _number(spec.get("p"), 0)
        if kind == "constant" and "value" in spec:
            return _number(spec["value"])
    return default


Bounds = dict[str, tuple[int, int]]
"""``{item: (fewest, most)}`` one action can drop."""


def _number_bounds(spec: Any, default: tuple[float, float] = (1.0, 1.0)) -> tuple[float, float]:
    """Smallest and largest value of a number provider (constant, uniform, binomial)."""
    if isinstance(spec, (int, float)):
        return float(spec), float(spec)
    if isinstance(spec, dict):
        kind = _short(str(spec.get("type", "")))
        if kind in {"uniform", ""} and "min" in spec and "max" in spec:
            return _number_bounds(spec["min"])[0], _number_bounds(spec["max"])[1]
        if kind == "binomial":
            return 0.0, _number_bounds(spec.get("n"), (0.0, 0.0))[1]
        if kind == "constant" and "value" in spec:
            return _number_bounds(spec["value"])
    return default


def _merge(into: dict[str, list[float]], got: Bounds | dict[str, tuple[float, float]], scale: tuple[float, float] = (1, 1)) -> None:
    for k, (lo, hi) in got.items():
        cur = into.setdefault(k, [0.0, 0.0])
        cur[0] += scale[0] * lo
        cur[1] += scale[1] * hi


class LootEvaluator:
    def __init__(self, view: DataView, ctx: LootContext | None = None) -> None:
        self.view = view
        self.ctx = ctx or LootContext()

    # ------------------------------------------------------------------ conditions

    def _condition(self, cond: dict[str, Any]) -> float:
        """Probability-ish weight in [0, 1] that the condition holds under ordinary play."""
        kind = _short(str(cond.get("condition", "")))
        if kind == "inverted":
            return 1.0 - min(1.0, self._condition(cond.get("term", {})))
        if kind in {"alternative", "any_of"}:
            terms = [self._condition(t) for t in cond.get("terms", [])]
            return max(terms, default=0.0)
        if kind == "all_of":
            out = 1.0
            for t in cond.get("terms", []):
                out *= self._condition(t)
            return out
        if kind == "match_tool":
            return 1.0 if self._tool_matches(cond.get("predicate", {})) else 0.0
        if kind == "killed_by_player":
            return 1.0 if self.ctx.killed_by_player else 0.0
        if kind == "random_chance":
            return min(1.0, _number(cond.get("chance"), 1.0))
        if kind == "random_chance_with_looting":
            return min(1.0, _number(cond.get("chance"), 1.0))
        if kind == "table_bonus":
            chances = cond.get("chances") or [1.0]
            return min(1.0, float(chances[0]))
        if kind == "entity_properties":
            flags = (cond.get("predicate") or {}).get("flags") or {}
            if "is_on_fire" in flags:
                return 1.0 if bool(flags["is_on_fire"]) == self.ctx.on_fire else 0.0
            return 1.0
        # survives_explosion, block_state_property, location_check, weather/time/value checks,
        # damage_source_properties, reference, ...: possible in ordinary play
        return 1.0

    def _tool_matches(self, predicate: dict[str, Any]) -> bool:
        if predicate.get("enchantments"):
            wants_silk = any(_short(str(e.get("enchantment", ""))) == "silk_touch" for e in predicate["enchantments"])
            return self.ctx.silk_touch if wants_silk else False
        items = [_short(i) for i in predicate.get("items", [])]
        if "tag" in predicate:
            try:
                items += list(self.view.tag("items", predicate["tag"]))
            except KeyError:
                pass
        if items:
            return any(i.endswith(TOOL_SUFFIXES) for i in items)
        return True

    def _conditions(self, node: dict[str, Any]) -> float:
        p = 1.0
        for cond in node.get("conditions", []) or []:
            p *= self._condition(cond)
        return p

    # ------------------------------------------------------------------ entries

    def _count(self, entry: dict[str, Any]) -> float:
        count = 1.0
        for fn in entry.get("functions", []) or []:
            kind = _short(str(fn.get("function", "")))
            if self._conditions(fn) == 0:
                continue
            if kind == "set_count":
                value = _number(fn.get("count"), 1.0)
                count = count + value if fn.get("add") else value
            elif kind == "limit_count":
                limit = fn.get("limit", {})
                if isinstance(limit, dict):
                    if "max" in limit:
                        count = min(count, _number(limit["max"], count))
                    if "min" in limit:
                        count = max(count, _number(limit["min"], count))
        return max(0.0, count)

    def _entry(self, entry: dict[str, Any], depth: int) -> tuple[float, dict[str, float]]:
        """(probability the entry's conditions hold, expected drops when they do)."""
        p = self._conditions(entry)
        if p == 0:
            return 0.0, {}
        kind = _short(str(entry.get("type", "")))
        out: dict[str, float] = {}
        if kind == "item":
            out[_short(entry["name"])] = self._count(entry)
        elif kind == "tag":
            try:
                members = sorted(self.view.tag("items", entry["name"]))
            except KeyError:
                members = []
            if entry.get("expand") and members:
                share = self._count(entry) / len(members)
                out = {m: share for m in members}
            else:
                out = {m: self._count(entry) for m in members}
        elif kind == "loot_table" and depth < 8:
            out = self.evaluate(_short(entry.get("name", "")), depth + 1)
        elif kind == "alternatives":
            # the first child whose conditions hold is used
            remaining = 1.0
            for child in entry.get("children", []):
                cp, got = self._entry(child, depth)
                for k, v in got.items():
                    out[k] = out.get(k, 0.0) + remaining * cp * v
                remaining *= 1.0 - cp
                if remaining <= 0:
                    break
        elif kind == "group":
            for child in entry.get("children", []):
                cp, got = self._entry(child, depth)
                for k, v in got.items():
                    out[k] = out.get(k, 0.0) + cp * v
        elif kind == "sequence":
            reach = 1.0
            for child in entry.get("children", []):
                cp, got = self._entry(child, depth)
                reach *= cp
                if reach <= 0:
                    break
                for k, v in got.items():
                    out[k] = out.get(k, 0.0) + reach * v
        # empty, dynamic: nothing
        return p, out

    def _pool(self, pool: dict[str, Any], depth: int) -> dict[str, float]:
        p_pool = self._conditions(pool)
        if p_pool == 0:
            return {}
        rolls = _number(pool.get("rolls"), 1.0)
        # Each roll picks one entry by weight among those whose conditions hold. With entry
        # i holding with probability c_i, its expected share is c_i * w_i / (w_i + sum_j c_j w_j).
        cands = []
        for entry in pool.get("entries", []):
            cp, got = self._entry(entry, depth)
            if cp > 0:
                cands.append((float(entry.get("weight", 1)), cp, got))
        expected_weight = sum(w * c for w, c, _ in cands)
        out: dict[str, float] = {}
        for w, c, got in cands:
            competing = w + expected_weight - w * c
            share = c * w / competing if competing > 0 else 0.0
            for k, v in got.items():
                out[k] = out.get(k, 0.0) + p_pool * rolls * share * v
        return out

    def evaluate(self, table: str, depth: int = 0) -> dict[str, float]:
        """Expected drops ``{item: count}`` of a loot table id such as ``blocks/iron_ore``."""
        data = self.view.loot_tables.get(table)
        if data is None:
            return {}
        out: dict[str, float] = {}
        for pool in data.get("pools", []) or []:
            for k, v in self._pool(pool, depth).items():
                out[k] = out.get(k, 0.0) + v
        return {k: round(v, 4) for k, v in sorted(out.items()) if v > 0}

    # ------------------------------------------------------------------ bounds
    #
    # The same tables read as ranges: what one action drops at least and at most. Conditions
    # that hold with probability 1 are certain, 0 impossible, anything else may go either way.
    # Server validation uses the ranges to judge single, random outcomes.

    def _count_bounds(self, entry: dict[str, Any]) -> tuple[float, float]:
        lo = hi = 1.0
        for fn in entry.get("functions", []) or []:
            p = self._conditions(fn)
            if p == 0:
                continue
            kind = _short(str(fn.get("function", "")))
            new_lo, new_hi = lo, hi
            if kind == "set_count":
                v_lo, v_hi = _number_bounds(fn.get("count"))
                new_lo, new_hi = (lo + v_lo, hi + v_hi) if fn.get("add") else (v_lo, v_hi)
            elif kind == "limit_count":
                limit = fn.get("limit", {})
                if isinstance(limit, (int, float)):
                    limit = {"min": limit, "max": limit}
                if isinstance(limit, dict):
                    if "max" in limit:
                        m_lo, m_hi = _number_bounds(limit["max"], (hi, hi))
                        new_lo, new_hi = min(new_lo, m_lo), min(new_hi, m_hi)
                    if "min" in limit:
                        m_lo, m_hi = _number_bounds(limit["min"], (lo, lo))
                        new_lo, new_hi = max(new_lo, m_lo), max(new_hi, m_hi)
            elif kind == "apply_bonus" and _short(str(fn.get("formula", ""))) == "binomial_with_bonus_count":
                new_hi = hi + float((fn.get("parameters") or {}).get("extra", 0))
            if p >= 1:
                lo, hi = new_lo, new_hi
            else:
                lo, hi = min(lo, new_lo), max(hi, new_hi)
        return max(0.0, lo), max(0.0, hi)

    def _entry_bounds(self, entry: dict[str, Any], depth: int) -> tuple[float, dict[str, tuple[float, float]]]:
        """(probability the entry's conditions hold, drop ranges when they do)."""
        p = self._conditions(entry)
        if p == 0:
            return 0.0, {}
        kind = _short(str(entry.get("type", "")))
        acc: dict[str, list[float]] = {}
        if kind == "item":
            acc[_short(entry["name"])] = list(self._count_bounds(entry))
        elif kind == "tag":
            try:
                members = sorted(self.view.tag("items", entry["name"]))
            except KeyError:
                members = []
            lo, hi = self._count_bounds(entry)
            for m in members:
                acc[m] = [lo if not entry.get("expand") or len(members) == 1 else 0.0, hi]
        elif kind == "loot_table" and depth < 8:
            _merge(acc, self.bounds(_short(entry.get("name", "")), depth + 1))
        elif kind == "alternatives":
            # the first child whose conditions hold is used; an uncertain child may be skipped
            options: list[dict[str, tuple[float, float]]] = []
            certain = False
            for child in entry.get("children", []):
                cp, got = self._entry_bounds(child, depth)
                if cp > 0:
                    options.append(got)
                if cp >= 1:
                    certain = True
                    break
            for k in {k for o in options for k in o}:
                los = [o.get(k, (0.0, 0.0))[0] for o in options]
                acc[k] = [min(los) if certain else 0.0, max(o.get(k, (0.0, 0.0))[1] for o in options)]
        elif kind in {"group", "sequence"}:
            sure = True
            for child in entry.get("children", []):
                cp, got = self._entry_bounds(child, depth)
                if cp == 0 and kind == "sequence":
                    break
                _merge(acc, got, (1.0 if cp >= 1 and sure else 0.0, 1.0))
                if kind == "sequence" and cp < 1:
                    sure = False
        # empty, dynamic: nothing
        return p, {k: (v[0], v[1]) for k, v in acc.items()}

    def _pool_bounds(self, pool: dict[str, Any], depth: int) -> dict[str, tuple[float, float]]:
        p_pool = self._conditions(pool)
        if p_pool == 0:
            return {}
        r_lo, r_hi = _number_bounds(pool.get("rolls"), (1.0, 1.0))
        cands = []
        for entry in pool.get("entries", []):
            cp, got = self._entry_bounds(entry, depth)
            if cp > 0:
                cands.append((cp, got))
        # each roll picks one entry among those whose conditions hold
        all_certain = p_pool >= 1 and all(cp >= 1 for cp, _ in cands)
        out = {}
        for k in {k for _, got in cands for k in got}:
            lo = min(got.get(k, (0.0, 0.0))[0] for _, got in cands) if all_certain else 0.0
            hi = max(got.get(k, (0.0, 0.0))[1] for _, got in cands)
            out[k] = (r_lo * lo, r_hi * hi)
        return out

    def bounds(self, table: str, depth: int = 0) -> Bounds:
        """Fewest and most of each item one action can drop, e.g. ``{"raw_copper": (2, 5)}``."""
        data = self.view.loot_tables.get(table)
        if data is None:
            return {}
        acc: dict[str, list[float]] = {}
        for pool in data.get("pools", []) or []:
            _merge(acc, self._pool_bounds(pool, depth))
        return {k: (max(0, math.floor(lo + 1e-9)), math.ceil(hi - 1e-9)) for k, (lo, hi) in sorted(acc.items()) if hi > 0}
