"""Scripted body sessions: server commands, actions and expectations in one YAML file.

Scripts are how skills are tested against a real server, and the building block for probes
that check a rule change is observable (the same script run in a Vanilla and a Mirror world
should disagree exactly where the rule says it will).

    steps:
      - rcon: give {player} oak_log 2
      - act: craft_grid
        args: {station: inventory, grid: [[oak_log]]}
        expect: {status: ok, produced: {oak_planks: 4}, consumed: {oak_log: 1}}
      - rcon: setblock {x+2} {y} {z} iron_ore

Placeholders in ``rcon`` lines: ``{player}`` and the body's block position ``{x}``, ``{y}``,
``{z}``, optionally with an integer offset (``{x+2}``, ``{y-1}``).
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mirrorcraft.core.errors import ConfigError
from mirrorcraft.env.types import ActionResult
from mirrorcraft.server.controls import is_command_error

if TYPE_CHECKING:
    from mirrorcraft.env.body import Body
    from mirrorcraft.server.instance import ServerInstance

_PLACEHOLDER = re.compile(r"\{(player|x|y|z)([+-]\d+)?\}")


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | list[str] | None = None
    produced: dict[str, int] | None = None
    """Exact produced items (nothing else may appear)."""
    consumed: dict[str, int] | None = None
    """Exact consumed items."""
    produced_any: list[str] | None = None
    """At least one of these items must be produced."""
    produced_none: list[str] | None = None
    """None of these items may be produced."""

    def check(self, result: ActionResult) -> list[str]:
        problems = []
        statuses = [self.status] if isinstance(self.status, str) else self.status
        if statuses is not None and result.status not in statuses:
            problems.append(f"status {result.status!r} not in {statuses}")
        if self.produced is not None and result.produced != self.produced:
            problems.append(f"produced {result.produced} != {self.produced}")
        if self.consumed is not None and result.consumed != self.consumed:
            problems.append(f"consumed {result.consumed} != {self.consumed}")
        if self.produced_any is not None and not any(i in result.produced for i in self.produced_any):
            problems.append(f"produced {result.produced} has none of {self.produced_any}")
        if self.produced_none is not None:
            hit = [i for i in self.produced_none if i in result.produced]
            if hit:
                problems.append(f"produced forbidden {hit}")
        return problems


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rcon: str | None = None
    act: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    expect: Expect | None = None
    observe: bool = False
    wait_s: float | None = None
    name: str | None = None
    settle_s: float = 0.3
    """After an rcon step: time for the resulting block/entity updates to reach the body
    (the server broadcasts them on its next tick, after the RCON reply)."""

    @model_validator(mode="after")
    def _one_kind(self) -> Step:
        kinds = [k for k in ("rcon", "act", "wait_s") if getattr(self, k) is not None] + (["observe"] if self.observe else [])
        if len(kinds) != 1:
            raise ValueError(f"a step needs exactly one of rcon/act/observe/wait_s, got {kinds or 'none'}")
        if self.expect is not None and self.act is None:
            raise ValueError("expect only applies to act steps")
        return self


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = ""
    steps: list[Step]

    @classmethod
    def load(cls, path: Path) -> Script:
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
            return cls.model_validate(data)
        except (OSError, yaml.YAMLError, ValueError) as exc:
            raise ConfigError(f"invalid script {path}: {exc}") from exc


@dataclass
class StepOutcome:
    index: int
    label: str
    passed: bool
    problems: list[str] = field(default_factory=list)
    result: ActionResult | None = None
    reply: str | None = None
    observation: dict[str, Any] | None = None

    def line(self) -> str:
        mark = "PASS" if self.passed else "FAIL"
        text = f"[{self.index + 1}] {mark} {self.label}"
        if self.result is not None:
            text += f"\n      {self.result.summary()}"
        if self.reply:
            text += f"\n      server: {self.reply.strip()}"
        for p in self.problems:
            text += f"\n      ! {p}"
        return text


def fill_placeholders(command: str, player: str, position: tuple[int, int, int] | None) -> str:
    def sub(m: re.Match[str]) -> str:
        key, offset = m.group(1), int(m.group(2) or 0)
        if key == "player":
            return player
        if position is None:
            raise ValueError("position placeholders need a connected body")
        return str(position["xyz".index(key)] + offset)

    return _PLACEHOLDER.sub(sub, command)


def _block_position(body: Body) -> tuple[int, int, int]:
    p = body.observe().position
    return (math.floor(p.x), math.floor(p.y), math.floor(p.z))


def run_script(script: Script, body: Body, server: ServerInstance | None, player: str) -> list[StepOutcome]:
    outcomes = []
    for i, step in enumerate(script.steps):
        if step.rcon is not None:
            if server is None:
                outcomes.append(StepOutcome(i, f"rcon {step.rcon}", False, ["no managed server for rcon steps"]))
                continue
            position = _block_position(body) if re.search(r"\{[xyz]", step.rcon) else None
            command = fill_placeholders(step.rcon, player, position)
            reply = server.command(command)
            bad = is_command_error(reply)
            time.sleep(step.settle_s)
            outcomes.append(StepOutcome(i, step.name or f"rcon {command}", not bad, ["server rejected the command"] if bad else [], reply=reply))
        elif step.act is not None:
            result = body.act(step.act, step.args)
            problems = step.expect.check(result) if step.expect else []
            outcomes.append(StepOutcome(i, step.name or result.call_text(), not problems, problems, result=result))
        elif step.observe:
            obs = body.observe().model_dump()
            outcomes.append(StepOutcome(i, step.name or "observe", True, observation=obs))
        else:
            time.sleep(step.wait_s or 0)
            outcomes.append(StepOutcome(i, step.name or f"wait {step.wait_s}s", True))
    return outcomes
