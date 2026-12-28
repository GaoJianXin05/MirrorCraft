"""Shared state for designers: vanilla data, the cached Vanilla graph, tasks, catalog and checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Protocol

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import MirrorCraftError
from mirrorcraft.core.registry import Registry
from mirrorcraft.rules.vanilla import VanillaData
from mirrorcraft.rules.analyze import StaticReport, analyze
from mirrorcraft.rules.catalog import Catalog, build_catalog
from mirrorcraft.rules.graph import WorldGraph
from mirrorcraft.rules.manifest import CompiledPack, ManifestError, RuleManifest, compile_manifest
from mirrorcraft.rules.profile import AnalysisPolicy
from mirrorcraft.rules.view import DataView
from mirrorcraft.tasks import TaskSpec


class DesignFailed(MirrorCraftError):
    """A designer could not produce an acceptable candidate within its budget."""


@dataclass
class Evaluation:
    """A candidate manifest after compilation and static analysis."""

    manifest: RuleManifest
    compiled: CompiledPack | None = None
    report: StaticReport | None = None
    compile_errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.compiled is not None and self.report is not None and self.report.ok

    def signature(self) -> frozenset[str]:
        """The set of changed actions (two Mirrors with equal signatures test the same thing)."""
        return frozenset(c.key for c in self.report.changes) if self.report else frozenset()

    def feedback(self) -> dict[str, Any]:
        """The static report in the shape the Designer and Judge prompts expect."""
        if self.compile_errors:
            return {"verdict": "fail", "hard_failures": [f"compile: {e}" for e in self.compile_errors], "warnings": []}
        assert self.report is not None
        data = self.report.model_dump(mode="json")
        for c in data["changes"]:
            c.pop("vanilla", None)
            c.pop("mirror", None)
        return data


class DesignContext:
    """Everything a designer needs, built once per suite."""

    def __init__(self, cfg: MirrorCraftConfig, vanilla: VanillaData | None = None, tasks: list[str] | None = None) -> None:
        self.cfg = cfg
        self.vanilla = vanilla or VanillaData.for_config(cfg)
        specs = cfg.task_specs()
        self.tasks: list[TaskSpec] = [specs[t] for t in (tasks or cfg.suite.tasks)]
        self.allowed_ops = cfg.rules.operators
        self.policy: AnalysisPolicy = cfg.rules.policy

    @cached_property
    def view(self) -> DataView:
        return DataView(self.vanilla)

    @cached_property
    def graph(self) -> WorldGraph:
        return WorldGraph(self.view, self.cfg.rules.world)

    @cached_property
    def catalog(self) -> Catalog:
        return build_catalog(self.graph, self.tasks, allowed_ops=self.allowed_ops)

    def task_specs(self, ids: list[str]) -> list[TaskSpec]:
        specs = self.cfg.task_specs()
        return [specs[t] for t in ids if t in specs]

    def evaluate(self, manifest: RuleManifest, *, policy: AnalysisPolicy | None = None) -> Evaluation:
        unknown = [t for t in manifest.selected_tasks if t not in self.cfg.task_specs()]
        if unknown:
            return Evaluation(manifest, compile_errors=[f"unknown selected_tasks {unknown}"])
        try:
            compiled = compile_manifest(manifest, self.vanilla, allowed_ops=self.allowed_ops)
        except ManifestError as exc:
            return Evaluation(manifest, compile_errors=exc.problems or [str(exc)])
        tasks = self.task_specs(manifest.selected_tasks) or self.tasks
        report = analyze(
            self.view, compiled.view(self.vanilla), self.cfg.rules.world, tasks, policy or self.policy,
            vanilla_graph=self.graph, rules=compiled.rule_groups(),
        )
        return Evaluation(manifest, compiled, report)


@dataclass
class DesignResult:
    evaluation: Evaluation
    attempts: int = 1
    log: list[dict[str, Any]] = field(default_factory=list)
    """Per-round records (prompts, raw responses, reports) for auditing LLM designs."""


class Designer(Protocol):
    name: str

    def design(
        self, mirror_id: str, *, seed: int, avoid: set[frozenset[str]], usage: dict[str, int], theme: str = ""
    ) -> DesignResult:
        """Produce one statically valid Mirror whose signature is not in ``avoid``."""
        ...


DESIGNERS: Registry[Any] = Registry("designers")
"""Designer factories: ``DESIGNERS.get(name)(ctx)`` -> :class:`Designer`."""
