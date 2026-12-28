"""Static analysis of a rule datapack against vanilla, for a world profile and task set.

The report answers the construction questions of the paper's Appendix F without running
Minecraft:

- **changes**: every action outcome (transition) that differs between the Vanilla and the
  Mirror data view, described in plain words;
- **observable**: whether an agent repeating the vanilla action would see a different result
  (different output, a missing result, a tool or station requirement);
- **relevant**: whether the changed action lies on a shortest route to a selected task's
  milestones in Vanilla (an agent pursuing the task runs into it) or in the Mirror (the agent
  needs it to adapt, like the second half of a swap);
- **encounterable**: whether the agent can still attempt the action in the Mirror world (a
  change is shadowed when another change removes its usual inputs);
- **route-preserving**: every selected task stays reachable in the Mirror world.

Checks are made per *rule*: one manifest change may touch several actions ("every log
yields two matching planks"), and it passes when at least one of its actions is relevant,
encounterable and observable. Packs without a manifest are checked per action. Hard failures
make a candidate unacceptable; warnings (shortcuts, very long detours) are for the Judge.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from mirrorcraft.rules.graph import ENCHANTED, Transition, WorldGraph
from mirrorcraft.rules.profile import AnalysisPolicy, WorldProfile
from mirrorcraft.rules.view import DataView
from mirrorcraft.tasks import TaskSpec

ALLOWED_DATA = ("recipes", "loot_tables", "tags")


class RuleGroup(BaseModel):
    """One rule of a manifest and the actions it may change (input to :func:`analyze`)."""

    id: str
    label: str
    actions: list[str]


class ChangeReport(BaseModel):
    key: str
    skill: str
    status: Literal["modified", "added", "removed"]
    description: str
    observable: bool
    reasons: list[str] = Field(default_factory=list)
    """What an agent repeating the vanilla action would notice."""
    encounterable: bool = True
    """The agent can attempt the action in the Mirror (its usual requirements are obtainable)."""
    relevant_tasks: list[str] = Field(default_factory=list)
    relevant_milestones: list[str] = Field(default_factory=list)
    relevant_via: list[Literal["vanilla", "mirror"]] = Field(default_factory=list)
    """``vanilla``: on a Vanilla route (the agent runs into it); ``mirror``: on a Mirror route
    (the agent needs it to adapt, e.g. the second half of a swap)."""
    rule: str | None = None
    vanilla: dict[str, Any] | None = None
    mirror: dict[str, Any] | None = None


class RuleReport(BaseModel):
    id: str
    label: str
    actions: list[str]
    """Changed actions attributed to this rule."""
    observable: bool
    enabling: bool
    """Purely additive but used by a Mirror route (e.g. the new end of a route substitution)."""
    encounterable: bool
    relevant_tasks: list[str]
    problems: list[str] = Field(default_factory=list)


class MilestoneReport(BaseModel):
    id: str
    vanilla: bool
    mirror: bool


class TaskReport(BaseModel):
    id: str
    vanilla_reachable: bool
    mirror_reachable: bool
    milestones: list[MilestoneReport]
    vanilla_route: list[str]
    mirror_route: list[str]
    changes_on_route: list[str]
    route_ratio: float | None = None
    """Mirror route length / Vanilla route length (one typical derivation each)."""


class StaticReport(BaseModel):
    schema_version: str = "1.0"
    kind: str = "mirror"
    verdict: Literal["pass", "fail"]
    hard_failures: list[str]
    warnings: list[str]
    rules: list[RuleReport] = Field(default_factory=list)
    changes: list[ChangeReport]
    tasks: list[TaskReport]
    pack_files: dict[str, int] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.verdict == "pass"

    def summary(self) -> str:
        lines = [f"verdict: {self.verdict} ({len(self.rules)} rules, {len(self.changes)} changed actions)"]
        by_rule: dict[str | None, list[ChangeReport]] = {}
        for c in self.changes:
            by_rule.setdefault(c.rule, []).append(c)
        for r in self.rules:
            flags = []
            flags.append("observable" if r.observable else "enabling" if r.enabling else "NOT observable")
            flags.append(f"relevant to {', '.join(r.relevant_tasks)}" if r.relevant_tasks else "not on any task route")
            if not r.encounterable:
                flags.append("NOT encounterable")
            lines.append(f"  rule {r.id} ({r.label}) [{'; '.join(flags)}]")
            for c in by_rule.get(r.id, []):
                mark = "" if c.relevant_tasks else " (off-route)"
                lines.append(f"    - {c.description}{mark}")
        for t in self.tasks:
            lines.append(
                f"  task {t.id}: vanilla {'ok' if t.vanilla_reachable else 'UNREACHABLE'}, "
                f"mirror {'ok' if t.mirror_reachable else 'UNREACHABLE'} "
                f"(route {len(t.vanilla_route)} -> {len(t.mirror_route)} actions)"
            )
        lines += [f"  HARD: {h}" for h in self.hard_failures]
        lines += [f"  warn: {w}" for w in self.warnings]
        return "\n".join(lines)


# ---------------------------------------------------------------------------- describing


def _fmt_count(n: float) -> str:
    return str(int(n)) if abs(n - round(n)) < 1e-6 else f"{n:.2f}".rstrip("0").rstrip(".")


def _fmt_outputs(outputs: dict[str, float]) -> str:
    shown = {i: n for i, n in outputs.items() if i != ENCHANTED}
    if not shown:
        return "nothing"
    return ", ".join(f"{i} x{_fmt_count(n)}" for i, n in sorted(shown.items(), key=lambda kv: (-kv[1], kv[0])))


def _fmt_inputs(sig: dict[str, Any]) -> str:
    slots = [s[0] if len(s) == 1 else "/".join(s[:3]) + ("/..." if len(s) > 3 else "") for s in sig["inputs"]]
    counts: dict[str, int] = {}
    for s in slots:
        counts[s] = counts.get(s, 0) + 1
    return " + ".join(f"{n} {s}" if n > 1 else s for s, n in sorted(counts.items()))


def _tool_floor(tools: list[str] | None) -> str:
    if tools is None:
        return "no tool"
    if not tools:
        return "no obtainable tool"
    order = ["wooden", "golden", "stone", "iron", "diamond", "netherite"]
    kinds = sorted({t.split("_", 1)[1] for t in tools if "_" in t})
    lowest = min((t.split("_", 1)[0] for t in tools), key=lambda m: order.index(m) if m in order else 99)
    article = "an" if lowest[:1] in "aeiou" else "a"
    return f"{article} {lowest} {'/'.join(kinds)} or better"


def _fmt_items(outputs: dict[str, float]) -> str:
    names = [i for i in sorted(outputs) if i != ENCHANTED]
    return "/".join(names) if names else "an enchanted item"


def describe(key: str, skill: str, vanilla: dict[str, Any] | None, mirror: dict[str, Any] | None) -> str:
    """One plain sentence naming the action as an agent would repeat it (vanilla terms) and what changed."""
    base = vanilla or mirror or {}
    target = key.split(":", 1)[1] if ":" in key else key
    same_outputs = vanilla is not None and mirror is not None and vanilla["outputs"] == mirror["outputs"]
    if skill == "mine":
        head = f"Mining {target}"
    elif skill == "attack":
        head = f"Defeating a {target}"
    elif skill == "smelt":
        stations = "/".join(base.get("stations", [])) or "furnace"
        what = f"{_fmt_items(base['outputs'])}" if same_outputs else _fmt_inputs(base)
        head = f"{'Making' if same_outputs else 'Processing'} {what} in a {stations}"
    elif skill == "craft_grid":
        what = _fmt_items(base["outputs"]) if same_outputs else _fmt_inputs(base)
        head = f"Crafting {what}" + (" at a crafting_table" if base.get("stations") else "")
    elif skill == "enchant":
        head = "Enchanting at an enchanting_table"
    else:
        head = f"{skill} ({target})"
    if mirror is None:
        return f"{head} no longer works (vanilla: {_fmt_outputs(vanilla['outputs'])})."  # type: ignore[index]
    if vanilla is None:
        return f"{head} yields {_fmt_outputs(mirror['outputs'])} (new)."
    parts = []
    if mirror["outputs"] != vanilla["outputs"]:
        parts.append(f"yields {_fmt_outputs(mirror['outputs'])} (vanilla: {_fmt_outputs(vanilla['outputs'])})")
    if mirror["tools"] != vanilla["tools"]:
        parts.append(f"requires {_tool_floor(mirror['tools'])} (vanilla: {_tool_floor(vanilla['tools'])})")
    if mirror["inputs"] != vanilla["inputs"]:
        parts.append(f"takes {_fmt_inputs(mirror)} (vanilla: {_fmt_inputs(vanilla)})")
    if mirror["stations"] != vanilla["stations"] or mirror["fuel"] != vanilla["fuel"]:
        parts.append(f"needs a {'/'.join(mirror['stations']) or 'no station'} (vanilla: {'/'.join(vanilla['stations']) or 'no station'})")
    return f"{head} " + "; ".join(parts) + "."


# ---------------------------------------------------------------------------- observability


def _typical_inputs(t: Transition, graph: WorldGraph) -> list[str]:
    r = graph.reachability
    out = []
    for slot in t.inputs:
        best = r._best(slot)
        out.append(best if best else sorted(slot)[0] if slot else "")
    return out


def _accepts(slots: list[list[str]], items: list[str]) -> bool:
    """Can ``items`` fill ``slots`` one-to-one (greedy on the most constrained slot first)?"""
    if len(slots) != len(items):
        return False
    remaining = list(items)
    for slot in sorted(slots, key=len):
        hit = next((i for i in remaining if i in slot), None)
        if hit is None:
            return False
        remaining.remove(hit)
    return True


def observability(t_v: Transition | None, t_m: Transition | None, vanilla: WorldGraph) -> list[str]:
    """Reasons an agent repeating the vanilla action would notice the change (empty: none)."""
    if t_v is None:
        return []  # a new action is only found by experimentation
    sv = t_v.signature()
    if t_m is None:
        return ["the action yields nothing"]
    sm = t_m.signature()
    reasons = []
    if sm["outputs"] != sv["outputs"]:
        if set(sm["outputs"]) != set(sv["outputs"]):
            reasons.append("different items")
        else:
            reasons.append("different quantity")
    if t_v.skill != "mine" or sm["tools"] != sv["tools"]:
        if t_v.inputs and not _accepts(sm["inputs"], _typical_inputs(t_v, vanilla)):
            reasons.append("the usual inputs no longer work")
    if sm["tools"] != sv["tools"]:
        before = set(sv["tools"] or [])
        after = set(sm["tools"] or [])
        # Loosening a requirement (more tools work) is invisible to an agent that keeps using the
        # vanilla tool, like a new recipe it is only found by experimentation.
        if not (sv["tools"] is not None and sm["tools"] is not None and after >= before):
            reasons.append("a tool that used to work no longer does")
    if sm["stations"] != sv["stations"] or sm["fuel"] != sv["fuel"]:
        reasons.append("a different station is needed")
    return reasons


# ---------------------------------------------------------------------------- analysis


def _pack_problems(view: DataView) -> tuple[list[str], dict[str, int]]:
    pack = view.pack
    hard = list(pack.errors)
    counts = {"recipes": len(pack.recipes), "loot_tables": len(pack.loot_tables), "tags": len(pack.tags)}
    if pack.advancements:
        hard.append(f"the pack edits advancements ({', '.join(sorted(pack.advancements))}); the success judge must stay fixed")
    if pack.other:
        hard.append(f"unsupported files in the pack: {', '.join(pack.other[:5])}" + (" ..." if len(pack.other) > 5 else ""))
    items = view.items
    for rid, recipe in sorted(pack.recipes.items()):
        res = view.recipe_result(recipe)
        if res is None:
            hard.append(f"recipe {rid} has no result")
            continue
        if res[0] not in items:
            hard.append(f"recipe {rid} produces unknown item {res[0]}")
        for slot in view.recipe_inputs(recipe):
            if not slot:
                hard.append(f"recipe {rid} has an ingredient that matches no item")
            unknown = sorted(i for i in slot if i not in items)
            if unknown:
                hard.append(f"recipe {rid} uses unknown items {unknown}")
    for tid in sorted(pack.loot_tables):
        for item in _loot_names(pack.loot_tables[tid]):
            if item not in items:
                hard.append(f"loot table {tid} drops unknown item {item}")
    return hard, counts


def _loot_names(node: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(node, dict):
        if str(node.get("type", "")).endswith("item") and "name" in node:
            name = str(node["name"])
            out.add(name[10:] if name.startswith("minecraft:") else name)
        for v in node.values():
            out |= _loot_names(v)
    elif isinstance(node, list):
        for v in node:
            out |= _loot_names(v)
    return out


def _encounterable(t_v: Transition | None, key: str, g_m: WorldGraph) -> bool:
    """Can the agent attempt this action in the Mirror world?"""
    r = g_m.reachability
    if t_v is None:  # a new action: attemptable once its own requirements are obtainable
        return key in r.enabled
    # the usual (Vanilla) requirements must still be obtainable, or the change is shadowed
    return all(any(o in r.rounds for o in options) for options in r._requirements(t_v))


def analyze(
    vanilla_view: DataView,
    mirror_view: DataView,
    world: WorldProfile,
    tasks: list[TaskSpec],
    policy: AnalysisPolicy | None = None,
    *,
    vanilla_graph: WorldGraph | None = None,
    rules: list[RuleGroup] | None = None,
) -> StaticReport:
    """Compare ``mirror_view`` with ``vanilla_view``.

    ``rules`` groups changed actions by manifest change (see ``RuleManifest.rule_groups``);
    without it every changed action is checked on its own. Pass ``vanilla_graph`` to reuse
    the Vanilla graph across calls.
    """
    policy = policy or AnalysisPolicy()
    hard, counts = _pack_problems(mirror_view)
    warnings: list[str] = []

    g_v = vanilla_graph or WorldGraph(vanilla_view, world)
    g_m = WorldGraph(mirror_view, world)

    # milestone route sets in Vanilla and in the Mirror decide relevance
    relevant_to: dict[str, set[tuple[str, str]]] = {}
    via: dict[str, set[str]] = {}
    task_reports = []
    for task in tasks:
        milestones = []
        v_route: list[str] = []
        m_route: list[str] = []
        for m in task.milestones:
            try:
                cv, cm = g_v.milestone(m), g_m.milestone(m)
            except KeyError as exc:
                hard.append(f"task {task.id}: {exc}")
                continue
            if cv.unknown_triggers:
                warnings.append(f"task {task.id}: milestone {m} uses triggers the analyzer does not model: {sorted(set(cv.unknown_triggers))}")
            milestones.append(MilestoneReport(id=m, vanilla=cv.reachable, mirror=cm.reachable))
            for side, check in (("vanilla", cv), ("mirror", cm)):
                for key in check.route_set:
                    relevant_to.setdefault(key, set()).add((task.id, m))
                    via.setdefault(key, set()).add(side)
            if m == task.final:
                v_route, m_route = list(cv.route), list(cm.route)
        v_ok = all(x.vanilla for x in milestones)
        m_ok = all(x.mirror for x in milestones)
        if not v_ok:
            hard.append(f"task {task.id} is not reachable even in Vanilla with this world profile")
        elif not m_ok and policy.require_reachable:
            lost = [x.id for x in milestones if not x.mirror]
            hard.append(f"task {task.id} becomes unreachable in the Mirror world (lost milestones: {', '.join(lost)})")
        ratio = len(m_route) / len(v_route) if v_ok and m_ok and v_route else None
        if ratio is not None:
            low, high = policy.warn_route_ratio
            if policy.min_route_ratio is not None and ratio < policy.min_route_ratio:
                hard.append(f"task {task.id}: the Mirror route is much shorter ({len(v_route)} -> {len(m_route)} actions)")
            elif ratio < low:
                warnings.append(f"task {task.id}: shortcut, the Mirror route is much shorter ({len(v_route)} -> {len(m_route)} actions); revise unless requested")
            if policy.max_route_ratio is not None and ratio > policy.max_route_ratio:
                hard.append(f"task {task.id}: the Mirror route is much longer ({len(v_route)} -> {len(m_route)} actions)")
            elif ratio > high:
                warnings.append(f"task {task.id}: the Mirror route is much longer ({len(v_route)} -> {len(m_route)} actions); check scarcity")
        task_reports.append(
            TaskReport(
                id=task.id, vanilla_reachable=v_ok, mirror_reachable=m_ok, milestones=milestones,
                vanilla_route=v_route, mirror_route=m_route, changes_on_route=[],
                route_ratio=round(ratio, 3) if ratio is not None else None,
            )
        )

    # every changed action
    rule_of: dict[str, str] = {}
    for group in rules or []:
        for key in group.actions:
            rule_of.setdefault(key, group.id)
    changes: list[ChangeReport] = []
    for key in sorted(set(g_v.transitions) | set(g_m.transitions)):
        t_v, t_m = g_v.transitions.get(key), g_m.transitions.get(key)
        sv = t_v.signature() if t_v else None
        sm = t_m.signature() if t_m else None
        if sv == sm:
            continue
        status = "modified" if t_v and t_m else ("added" if t_m else "removed")
        skill = (t_m or t_v).skill  # type: ignore[union-attr]
        reasons = observability(t_v, t_m, g_v)
        rel = sorted(relevant_to.get(key, set()))
        changes.append(
            ChangeReport(
                key=key, skill=skill, status=status, description=describe(key, skill, sv, sm),
                observable=bool(reasons), reasons=reasons, encounterable=_encounterable(t_v, key, g_m),
                relevant_tasks=sorted({t for t, _ in rel}), relevant_milestones=sorted({m for _, m in rel}),
                relevant_via=sorted(via.get(key, set())),  # type: ignore[arg-type]
                rule=rule_of.get(key, key), vanilla=sv, mirror=sm,
            )
        )
    for c in changes:
        for t in task_reports:
            if t.id in c.relevant_tasks:
                t.changes_on_route.append(c.key)

    # every rule: at least one of its actions must be relevant, encounterable and observable
    groups = list(rules or [])
    known = {g.id for g in groups}
    groups += [RuleGroup(id=c.key, label=c.key, actions=[c.key]) for c in changes if c.rule not in known]
    rule_reports = []
    for group in groups:
        mine = [c for c in changes if c.rule == group.id]
        useful = [c for c in mine if c.relevant_tasks and c.encounterable]
        observable = any(c.observable for c in useful)
        enabling = any(c.status == "added" and "mirror" in c.relevant_via for c in useful)
        problems = []
        if not mine:
            problems.append(f"rule {group.id} ({group.label}) changes no action in this world profile")
        else:
            if policy.require_relevant and not any(c.relevant_tasks for c in mine):
                problems.append(f"rule {group.id} ({group.label}): none of its changed actions is on a selected task route")
            elif policy.require_encounterable and not useful:
                problems.append(f"rule {group.id} ({group.label}): its relevant actions cannot be encountered in the Mirror (their usual inputs are no longer obtainable)")
            elif policy.require_observable and not (observable or enabling):
                problems.append(f"rule {group.id} ({group.label}): not observable by repeating the vanilla action")
            if all(c.status == "added" for c in mine) and enabling:
                warnings.append(f"rule {group.id} ({group.label}) only adds actions; the agent must discover them by experimentation")
        hard += problems
        rule_reports.append(
            RuleReport(
                id=group.id, label=group.label, actions=[c.key for c in mine], observable=observable, enabling=enabling,
                encounterable=bool(useful), relevant_tasks=sorted({t for c in mine for t in c.relevant_tasks}), problems=problems,
            )
        )

    effective = [r for r in rule_reports if r.actions]
    if len(effective) < policy.min_changes:
        hard.append(f"the pack has {len(effective)} effective rule change(s); at least {policy.min_changes} required")
    if len(effective) > policy.max_changes:
        hard.append(f"the pack has {len(effective)} rule changes; at most {policy.max_changes} allowed")

    return StaticReport(
        verdict="fail" if hard else "pass",
        hard_failures=hard,
        warnings=warnings,
        rules=rule_reports,
        changes=changes,
        tasks=task_reports,
        pack_files=counts,
    )
