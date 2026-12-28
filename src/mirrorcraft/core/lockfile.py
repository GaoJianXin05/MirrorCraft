"""Benchmark lockfile: freeze artifacts by content hash before any evaluation.

A benchmark is *frozen* once its worlds, datapacks, prompts and configs are
recorded here. The runner refuses to start when an artifact no longer matches
its recorded hash, which makes "frozen before evaluation" checkable.
"""

from __future__ import annotations

import datetime as _dt
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, Field

from mirrorcraft.core.hashing import sha256_tree


class LockEntry(BaseModel):
    path: str
    sha256: str
    kind: str = "artifact"


class Lockfile(BaseModel):
    version: int = 1
    created_at: str = Field(default_factory=lambda: _dt.datetime.now(_dt.timezone.utc).isoformat())
    entries: dict[str, LockEntry] = Field(default_factory=dict)

    @classmethod
    def build(cls, artifacts: Mapping[str, tuple[Path, str]], root: Path) -> Lockfile:
        """``artifacts`` maps a stable name to ``(path, kind)``; paths are stored relative to ``root``."""
        root = Path(root).resolve()
        entries = {}
        for name, (path, kind) in sorted(artifacts.items()):
            abs_path = Path(path).resolve()
            entries[name] = LockEntry(
                path=abs_path.relative_to(root).as_posix(),
                sha256=sha256_tree(abs_path),
                kind=kind,
            )
        return cls(entries=entries)

    def verify(self, root: Path) -> list[str]:
        """Return human-readable problems; an empty list means everything matches."""
        problems = []
        for name, entry in sorted(self.entries.items()):
            path = Path(root) / entry.path
            if not path.exists():
                problems.append(f"{name}: missing {entry.path}")
            elif sha256_tree(path) != entry.sha256:
                problems.append(f"{name}: content changed ({entry.path})")
        return problems

    def save(self, path: Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Lockfile:
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))
