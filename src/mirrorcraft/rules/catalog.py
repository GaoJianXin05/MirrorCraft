"""The catalog of editable targets: actions on the selected tasks' Vanilla routes.

A designer (random sampler, LLM or human) picks targets from here, so every candidate change
starts out task-relevant. The catalog is plain data and renders to text for prompts.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from mirrorcraft.rules.analyze import _fmt_inputs, _fmt_outputs, _tool_floor
from mirrorcraft.rules.graph import ENCHANTED, WorldGraph
from mirrorcraft.rules.operators import OPERATORS, get_operator
from mirrorcraft.tasks import TaskSpec

TARGETS_BY_SKILL: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {
    "mine": [
        ("loot_table", "blocks/{name}", ("loot_replace", "loot_count", "loot_extra")),
        ("block", "{name}", ("tool_tier",)),
    ],
    "attack": [("loot_table", "entities/{name}", ("loot_replace", "loot_count", "loot_extra"))],
    "craft_grid": [("recipe", "{name}", ("recipe_output", "recipe_ingredient", "recipe_remove"))],
    "smelt": [("recipe", "{name}", ("recipe_output", "recipe_station", "recipe_ingredient", "recipe_remove"))],
}


class CatalogEntry(BaseModel):
    target: str
    target_kind: str
    action: str
    """Transition key the target controls (e.g. ``mine:iron_ore``)."""
    vanilla: str
    """What the action does in Vanilla, in plain words."""
    operators: list[str]
    tasks: list[str]
    milestones: list[str]


class Catalog(BaseModel):
    tasks: list[str]
    entries: list[CatalogEntry]
    vocabulary: list[str] = Field(default_factory=list)
    """Items obtainable in the Vanilla world profile (safe choices for replacements)."""
    route_items: list[str] = Field(default_factory=list)
    """Items an agent meets on the selected tasks' Vanilla routes (the most discoverable choices)."""
    operators: dict[str, str] = Field(default_factory=dict)
    routes: dict[str, list[str]] = Field(default_factory=dict)
    """Per task: one typical Vanilla dependency route, in execution order."""

    def by_target(self) -> dict[str, CatalogEntry]:
        return {e.target: e for e in self.entries}

    def render(self, *, max_vocabulary: int = 400) -> str:
        lines = [f"Dependency routes (one typical Vanilla derivation per task):"]
        for task, steps in self.routes.items():
            lines.append(f"- {task}:")
            lines += [f"    {i}. {step}" for i, step in enumerate(steps, 1)]
        lines += ["", f"Editable targets on the Vanilla routes of: {', '.join(self.tasks)}", ""]
        for e in self.entries:
            lines.append(f"- [{e.target_kind}] {e.target} :: {e.vanilla}")
            lines.append(f"    operators: {', '.join(e.operators)}; tasks: {', '.join(e.tasks)}")
        vocab = self.vocabulary[:max_vocabulary]
        lines += ["", "Items on the task routes: " + ", ".join(self.route_items)]
        lines += [f"Obtainable items ({len(self.vocabulary)}): " + ", ".join(vocab) + (" ..." if len(self.vocabulary) > len(vocab) else "")]
        return "\n".join(lines)


def describe_action(skill: str, key: str, sig: dict[str, Any]) -> str:
    name = key.split(":", 1)[1] if ":" in key else key
    out = _fmt_outputs(sig["outputs"])
    if skill == "mine":
        text = f"mining {name} yields {out}"
        if sig["tools"] is not None:
            text += f"; requires {_tool_floor(sig['tools'])}"
        return text
    if skill == "attack":
        return f"defeating a {name} yields {out}"
    if skill == "smelt":
        return f"{'/'.join(sig['stations'])}: {_fmt_inputs(sig)} -> {out} (needs fuel)"
    if skill == "craft_grid":
        where = " at a crafting_table" if sig["stations"] else ""
        return f"crafting{where}: {_fmt_inputs(sig)} -> {out}"
    return f"{skill}: {out}"


def build_catalog(
    vanilla_graph: WorldGraph,
    tasks: list[TaskSpec],
    *,
    allowed_ops: list[str] | None = None,
) -> Catalog:
    allowed = set(allowed_ops) if allowed_ops is not None else set(OPERATORS.names())
    view = vanilla_graph.view
    block_info = view.vanilla.block_info
    relevant: dict[str, tuple[set[str], set[str]]] = {}
    for task in tasks:
        for m in task.milestones:
            for key in vanilla_graph.milestone(m).route_set:
                ts, ms = relevant.setdefault(key, (set(), set()))
                ts.add(task.id)
                ms.add(m)
    entries: list[CatalogEntry] = []
    for key in sorted(relevant):
        t = vanilla_graph.transitions.get(key)
        if t is None or t.skill not in TARGETS_BY_SKILL:
            continue
        name = key.split(":", 1)[1]
        sig = t.signature()
        for kind, pattern, ops in TARGETS_BY_SKILL[t.skill]:
            target = pattern.format(name=name)
            usable = [o for o in ops if o in allowed]
            if kind == "block" and not block_info.get(name, {}).get("requires_tool"):
                usable = []
            if not usable:
                continue
            ts, ms = relevant[key]
            entries.append(
                CatalogEntry(
                    target=target, target_kind=kind, action=key, vanilla=describe_action(t.skill, key, sig),
                    operators=usable, tasks=sorted(ts), milestones=sorted(ms),
                )
            )
    r = vanilla_graph.reachability
    vocabulary = sorted(i for i in r.rounds if i != ENCHANTED and i in view.items)
    route_items = sorted(
        {i for key in relevant if key in vanilla_graph.transitions for i in vanilla_graph.transitions[key].output_items}
        & set(vocabulary)
    )
    ops = {n: get_operator(n).summary for n in sorted(allowed) if n in OPERATORS}
    routes = {}
    for task in tasks:
        keys = vanilla_graph.milestone(task.final).route
        routes[task.id] = [
            describe_action(vanilla_graph.transitions[k].skill, k, vanilla_graph.transitions[k].signature())
            for k in keys if k in vanilla_graph.transitions and vanilla_graph.transitions[k].skill != "enchant"
        ] + (["enchant an item at an enchanting_table (lapis_lazuli, experience)"] if "enchant" in keys else [])
    return Catalog(tasks=[t.id for t in tasks], entries=entries, vocabulary=vocabulary, route_items=route_items, operators=ops, routes=routes)
