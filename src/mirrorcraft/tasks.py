"""Tasks: a goal text plus an ordered list of server-verified advancement milestones.

The success judge is the server's own advancement system, identical in Vanilla and Mirror
worlds (rule datapacks may never touch advancements). A task's target items are read from the
criteria of its final milestone, so custom tasks only need advancement ids.

The paper's three tasks are built in; more can be declared in config under ``tasks:``.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_ADV = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")


class TaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    goal: str
    milestones: list[str] = Field(min_length=1)
    """Advancement ids in dependency order; the last one means the task is complete."""
    values: list[int] | None = None
    """Score of each milestone (increasing, the last one 100). Default: evenly spaced."""
    budget: int | None = None
    """Default action budget (episode.budgets in config takes precedence)."""

    @field_validator("milestones")
    @classmethod
    def _check(cls, v: list[str]) -> list[str]:
        for m in v:
            if not _ADV.match(m):
                raise ValueError(f"milestone {m!r} is not a namespaced advancement id")
        if len(set(v)) != len(v):
            raise ValueError("milestones must be distinct")
        return v

    @model_validator(mode="after")
    def _check_values(self) -> TaskSpec:
        v = self.values
        if v is not None:
            if len(v) != len(self.milestones):
                raise ValueError("values needs one score per milestone")
            if v[-1] != 100 or any(a >= b for a, b in zip(v, v[1:])) or v[0] <= 0:
                raise ValueError("values must increase and end at 100")
        return self

    @property
    def final(self) -> str:
        return self.milestones[-1]

    def milestone_values(self) -> list[int]:
        n = len(self.milestones)
        return list(self.values) if self.values else [round(100 * (i + 1) / n) for i in range(n)]

    def progress_value(self, completed: set[str]) -> int:
        """Score of an episode: value of the deepest completed milestone, 0 if none (paper Eq. 1)."""
        values = self.milestone_values()
        return max((values[i] for i, m in enumerate(self.milestones) if m in completed), default=0)


def _story(*names: str) -> list[str]:
    return [f"minecraft:story/{n}" for n in names]


BUILTIN_TASKS: dict[str, TaskSpec] = {
    t.id: t
    for t in (
        TaskSpec(
            id="iron_armor",
            goal="Obtain any one piece of iron armor.",
            milestones=_story("mine_stone", "upgrade_tools", "smelt_iron", "obtain_armor"),
            values=[15, 35, 65, 100],
            budget=50,
        ),
        TaskSpec(
            id="diamond",
            goal="Obtain a diamond.",
            milestones=_story("mine_stone", "upgrade_tools", "smelt_iron", "iron_tools", "mine_diamond"),
            values=[10, 25, 50, 70, 100],
            budget=50,
        ),
        TaskSpec(
            id="enchantment",
            goal="Enchant an item at an enchanting table.",
            milestones=_story(
                "mine_stone", "upgrade_tools", "smelt_iron", "iron_tools", "mine_diamond", "form_obsidian", "enchant_item"
            ),
            values=[10, 25, 45, 60, 75, 90, 100],
            budget=75,
        ),
    )
}


def load_tasks(extra: dict[str, dict[str, Any]] | None = None) -> dict[str, TaskSpec]:
    """Built-in tasks plus/overridden by config-declared ones (``{id: {goal, milestones, ...}}``)."""
    tasks = dict(BUILTIN_TASKS)
    for task_id, data in (extra or {}).items():
        tasks[task_id] = TaskSpec.model_validate({"id": task_id, **data})
    return tasks
