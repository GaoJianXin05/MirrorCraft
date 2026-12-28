"""Named plugin registries.

Every extensible component (rule operators, tasks, agents, skills, LLM
providers, ...) lives in a :class:`Registry`. Built-ins register with the
decorator; third-party packages register through the entry-point group
``mirrorcraft.<kind>`` so they are picked up without touching this repo::

    [project.entry-points."mirrorcraft.agents"]
    my_agent = "my_pkg.agents:MyAgent"
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from importlib import metadata
from typing import Generic, TypeVar

T = TypeVar("T")


class RegistryError(KeyError):
    pass


class Registry(Generic[T]):
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: dict[str, T] = {}
        self._entry_points_loaded = False

    @property
    def entry_point_group(self) -> str:
        return f"mirrorcraft.{self.kind}"

    def add(self, name: str, obj: T, *, override: bool = False) -> T:
        if not name:
            raise RegistryError(f"{self.kind}: empty name")
        if name in self._items and not override:
            raise RegistryError(f"{self.kind}: {name!r} is already registered")
        self._items[name] = obj
        return obj

    def register(self, name: str | None = None, *, override: bool = False) -> Callable[[T], T]:
        def decorator(obj: T) -> T:
            key = name or getattr(obj, "name", None) or getattr(obj, "__name__", None)
            if not isinstance(key, str):
                raise RegistryError(f"{self.kind}: cannot infer a name for {obj!r}")
            return self.add(key, obj, override=override)

        return decorator

    def _load_entry_points(self) -> None:
        if self._entry_points_loaded:
            return
        self._entry_points_loaded = True
        for ep in metadata.entry_points(group=self.entry_point_group):
            if ep.name not in self._items:
                self._items[ep.name] = ep.load()

    def get(self, name: str) -> T:
        if name not in self._items:
            self._load_entry_points()
        try:
            return self._items[name]
        except KeyError:
            known = ", ".join(self.names()) or "(none)"
            raise RegistryError(f"unknown {self.kind} {name!r}; available: {known}") from None

    def names(self) -> list[str]:
        self._load_entry_points()
        return sorted(self._items)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self.names()

    def __iter__(self) -> Iterator[str]:
        return iter(self.names())

    def __len__(self) -> int:
        return len(self.names())
