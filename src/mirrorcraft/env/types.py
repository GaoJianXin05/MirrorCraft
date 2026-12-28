"""Typed views of what the Node body returns."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ActionResult(BaseModel):
    """One executed skill, judged only by what the server did.

    ``produced``/``consumed`` are the inventory difference measured after a server round trip;
    they are the agent's evidence about hidden rules.
    """

    model_config = ConfigDict(extra="allow")

    skill: str
    args: dict[str, Any] = Field(default_factory=dict)
    status: str
    message: str = ""
    produced: dict[str, int] = Field(default_factory=dict)
    consumed: dict[str, int] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)
    ticks: int = 0
    ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def changed(self) -> bool:
        return bool(self.produced or self.consumed)

    def call_text(self) -> str:
        args = ", ".join(f"{k}={json.dumps(v)}" for k, v in self.args.items())
        return f"{self.skill}({args})"

    def summary(self) -> str:
        """A compact line for logs and agent feedback."""
        parts = [f"{self.call_text()} -> {self.status}"]
        if self.message:
            parts.append(self.message)
        delta = [f"+{n} {k}" for k, n in self.produced.items()] + [f"-{n} {k}" for k, n in self.consumed.items()]
        parts.append(", ".join(delta) if delta else "inventory unchanged")
        return " | ".join(parts)


class Position(BaseModel):
    x: float
    y: float
    z: float


class NearbyEntity(BaseModel):
    id: str
    distance: float


class NearbyDrop(BaseModel):
    item: str
    count: int
    distance: float


class Observation(BaseModel):
    model_config = ConfigDict(extra="allow")

    position: Position
    dimension: str | None = None
    biome: str | None = None
    time_of_day: int | None = None
    health: float = 20
    food: float = 20
    experience: dict[str, float] = Field(default_factory=dict)
    held: str | None = None
    armor: dict[str, str] = Field(default_factory=dict)
    inventory: dict[str, int] = Field(default_factory=dict)
    nearby_blocks: dict[str, float] = Field(default_factory=dict)
    nearby_entities: list[NearbyEntity] = Field(default_factory=list)
    nearby_drops: list[NearbyDrop] = Field(default_factory=list)

    @property
    def level(self) -> int:
        return int(self.experience.get("level", 0))
