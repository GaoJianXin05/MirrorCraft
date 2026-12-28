"""The skill signatures shared with the Node body (``env/src/skills/spec.json``).

The JSON file is the single source of truth: the Node side validates arguments against it and
the Python side uses it to describe the action space to agents and to parse typed commands.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

SPEC_PATH = Path(__file__).resolve().parents[3] / "env" / "src" / "skills" / "spec.json"


@dataclass(frozen=True)
class SkillArg:
    name: str
    type: str
    required: bool = False
    default: Any = None
    min: int | None = None
    max: int | None = None
    values: tuple[str, ...] = ()

    def render(self) -> str:
        kind = {"string": "id", "int": "int", "enum": "|".join(self.values), "grid": "grid"}.get(self.type, self.type)
        text = f"{self.name}: {kind}"
        if self.type == "int" and self.min is not None and self.max is not None:
            text += f" {self.min}..{self.max}"
        if not self.required and self.default is not None:
            text += f" = {json.dumps(self.default)}"
        return text


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    args: tuple[SkillArg, ...]

    def signature(self) -> str:
        return f"{self.name}({', '.join(a.render() for a in self.args)})"

    def arg(self, name: str) -> SkillArg | None:
        return next((a for a in self.args if a.name == name), None)


@dataclass(frozen=True)
class SkillSpec:
    version: int
    statuses: dict[str, str]
    skills: tuple[Skill, ...]
    path: Path | None = field(default=None, compare=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any], path: Path | None = None) -> SkillSpec:
        skills = []
        for s in data["skills"]:
            args = tuple(
                SkillArg(
                    name=name,
                    type=a["type"],
                    required=bool(a.get("required", False)),
                    default=a.get("default"),
                    min=a.get("min"),
                    max=a.get("max"),
                    values=tuple(a.get("values", ())),
                )
                for name, a in s["args"].items()
            )
            skills.append(Skill(s["name"], s["description"], args))
        return cls(int(data["version"]), dict(data["statuses"]), tuple(skills), path)

    @classmethod
    def load(cls, path: Path | None = None) -> SkillSpec:
        path = Path(path) if path else SPEC_PATH
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")), path)

    @property
    def names(self) -> list[str]:
        return [s.name for s in self.skills]

    def get(self, name: str) -> Skill:
        for s in self.skills:
            if s.name == name:
                return s
        raise KeyError(f"unknown skill {name!r}; known: {', '.join(self.names)}")

    def subset(self, names: list[str] | None) -> SkillSpec:
        """The same spec restricted to ``names`` (in that order); ``None`` keeps all."""
        if names is None:
            return self
        return SkillSpec(self.version, self.statuses, tuple(self.get(n) for n in names), self.path)

    def describe(self) -> str:
        """Action-space text for agent prompts: one signature and description per skill."""
        return "\n".join(f"- {s.signature()}: {s.description}" for s in self.skills)

    def describe_statuses(self) -> str:
        return "\n".join(f"- {k}: {v}" for k, v in self.statuses.items())


@lru_cache(maxsize=1)
def default_spec() -> SkillSpec:
    return SkillSpec.load()


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def parse_command(line: str) -> tuple[str, dict[str, Any]]:
    """Parse ``skill key=value ...`` (values may be JSON) or ``{"skill": ..., "args": {...}}``.

    Used by the REPL and scripts; agents produce actions through their own parsers.
    """
    line = line.strip()
    if not line:
        raise ValueError("empty command")
    if line.startswith("{"):
        data = json.loads(line)
        if not isinstance(data, dict) or "skill" not in data:
            raise ValueError('JSON commands look like {"skill": "mine", "args": {"block": "stone"}}')
        return str(data["skill"]), dict(data.get("args") or {})
    parts = shlex.split(line, posix=True)
    name, args = parts[0], {}
    for token in parts[1:]:
        if "=" not in token:
            raise ValueError(f"expected key=value, got {token!r}")
        key, _, raw = token.partition("=")
        args[key] = _value(raw)
    return name, args
