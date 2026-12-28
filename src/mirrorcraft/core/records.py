"""Episode identity and JSONL records."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mirrorcraft.core.hashing import _json_default, hash_obj


class EpisodeKey(BaseModel):
    """Everything that defines one episode. Two runs with equal keys are the same episode.

    Paired comparisons match a Mirror key with the Vanilla key that differs only
    in ``condition``/``suite``/``disclosed``. Infrastructure faults are rerun
    under the same key, hence the same id.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    benchmark: str
    world: str
    condition: Literal["vanilla", "mirror"]
    suite: str | None = None
    task: str
    agent: str
    model: str
    budget: int = Field(ge=1)
    disclosed: bool = False
    repetition: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_condition(self) -> EpisodeKey:
        if self.condition == "vanilla":
            if self.suite is not None:
                raise ValueError("a vanilla episode has no rule suite")
            if self.disclosed:
                raise ValueError("rule disclosure only applies to mirror episodes")
        elif not self.suite:
            raise ValueError("a mirror episode needs a rule suite")
        return self

    @property
    def id(self) -> str:
        return "ep_" + hash_obj(self.model_dump(mode="json"), length=16)

    def vanilla_twin(self) -> EpisodeKey:
        return self.model_copy(update={"condition": "vanilla", "suite": None, "disclosed": False})


class JsonlWriter:
    """Append-only JSONL writer that flushes after each record."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: IO[str] | None = self.path.open("a", encoding="utf-8")

    def write(self, record: Mapping[str, Any] | BaseModel) -> None:
        if self._fh is None:
            raise ValueError(f"writer for {self.path} is closed")
        if isinstance(record, BaseModel):
            record = record.model_dump(mode="json")
        self._fh.write(json.dumps(record, ensure_ascii=False, default=_json_default) + "\n")
        self._fh.flush()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> JsonlWriter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)
