"""Validate a suite's Mirrors on a real server: the paper's integrity controls (Section 3.7).

One Vanilla world runs every probe once and a route for every task; then each Mirror world runs
its own probes and routes. Pairing the two gives each Mirror's verdict. Hard failures:

- load: wrong game version, pack not enabled, a pack recipe unknown to the server, a task
  advancement missing, or new errors in the server's startup log;
- prediction: a server result outside the static prediction (in either world);
- observability: a change the analyzer calls observable that gives the same result in both worlds;
- invariance: an unchanged route action whose results differ between the worlds;
- reachability: a selected task the scripted route cannot complete on the Mirror server;
- isolation: the body is an operator, offers rule or command access, returns text naming the
  Mirror, or offers a different interface than in Vanilla.

A route longer than the task's action budget is a warning: the paper allows interventions to
lengthen routes while the budget stays fixed.

Files: ``mirrors/<id>/validation.json`` per Mirror and ``validation.json`` for the suite, both
recorded in ``suite.lock.json``.
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from mirrorcraft.core.config import MirrorCraftConfig, ValidationConfig
from mirrorcraft.core.errors import EulaNotAccepted, InfraFault
from mirrorcraft.core.hashing import sha256_file
from mirrorcraft.core.packing import read_zip
from mirrorcraft.design.context import DesignContext
from mirrorcraft.rules.analyze import StaticReport
from mirrorcraft.rules.graph import WorldGraph
from mirrorcraft.rules.manifest import RuleManifest
from mirrorcraft.rules.view import DataView, PackFiles
from mirrorcraft.tasks import TaskSpec
from mirrorcraft.validate.outcome import signature
from mirrorcraft.validate.probes import Probe, build_probes
from mirrorcraft.validate.route import RouteResult, RouteRunner, simulate
from mirrorcraft.validate.session import Check, ProbeRun, WorldSession

SCHEMA = "1.0"
Progress = Callable[[str], None]


class WorldRun(BaseModel):
    world: str
    minecraft: str = ""
    seconds: float = 0.0
    load: list[Check] = Field(default_factory=list)
    isolation: list[Check] = Field(default_factory=list)
    interface: str | None = None
    log: list[str] = Field(default_factory=list)
    """Startup-log ERROR/WARN lines (for a Mirror: only those Vanilla does not print)."""
    probes: dict[str, ProbeRun] = Field(default_factory=dict)
    routes: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    """An infrastructure fault that persisted after the configured reruns."""


class PairedProbe(BaseModel):
    id: str
    purpose: Literal["changed", "control"]
    key: str
    label: str
    observable: bool
    discriminating: bool
    predicted: dict[str, str]
    vanilla: ProbeRun | None = None
    mirror: ProbeRun | None = None
    problems: list[str] = Field(default_factory=list)


class MirrorValidation(BaseModel):
    schema_version: str = SCHEMA
    mirror: str
    pack_sha256: str
    manifest_hash: str
    minecraft: str
    created_at: str
    verdict: Literal["pass", "fail"]
    hard_failures: list[str]
    warnings: list[str]
    summary: dict[str, Any]
    load: list[Check]
    isolation: list[Check]
    probes: list[PairedProbe]
    routes: list[dict[str, Any]]
    vanilla_routes: list[dict[str, Any]]
    seconds: float

    def lines(self) -> list[str]:
        s = self.summary
        out = [f"{self.mirror}: {self.verdict.upper()} - probes {s['probes_ok']}/{s['probes']}, "
               f"routes {s['routes_ok']}/{s['routes']}, checks {s['checks_ok']}/{s['checks']} ({self.seconds:.0f}s)"]
        out += [f"  FAIL {h}" for h in self.hard_failures]
        out += [f"  warn {w}" for w in self.warnings]
        return out


# ---------------------------------------------------------------------------- planning


@dataclass
class MirrorPlan:
    id: str
    pack: Path
    manifest: RuleManifest
    report: StaticReport
    graph: WorldGraph
    tasks: list[TaskSpec]
    probes: list[Probe]
    pack_sha256: str

    def secrets(self) -> list[str]:
        """Text only the Mirror's files contain; the body must never return any of it."""
        out = [self.id] if len(self.id) >= 3 else []
        out += [rid for rid in self.graph.view.pack.recipes if ":" in rid]
        out += [t for t in self.graph.view.pack.loot_tables if ":" in t]
        out += [s for s in [self.manifest.design_summary, *(c.rationale for c in self.manifest.changes)] if len(s) >= 16]
        return out


def plan_mirrors(cfg: MirrorCraftConfig, root: Path, ids: list[str] | None = None, ctx: DesignContext | None = None) -> tuple[DesignContext, list[MirrorPlan]]:
    ctx = ctx or DesignContext(cfg)
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    known = [row["id"] for row in index]
    unknown = sorted(set(ids or []) - set(known))
    if unknown:
        raise ValueError(f"not in this suite: {', '.join(unknown)} (have {', '.join(known)})")
    plans = []
    for mid in ids or known:
        mdir = root / "mirrors" / mid
        manifest = RuleManifest.load(mdir / "manifest.json")
        report = StaticReport.model_validate_json((mdir / "report.json").read_text(encoding="utf-8"))
        graph = WorldGraph(DataView(ctx.vanilla, PackFiles(dict(read_zip(mdir / "pack.zip")))), cfg.rules.world)
        tasks = ctx.task_specs(manifest.selected_tasks) or ctx.tasks
        probes = build_probes(ctx.graph, graph, report, tasks, cfg.validation)
        plans.append(MirrorPlan(mid, mdir / "pack.zip", manifest, report, graph, tasks, probes, sha256_file(mdir / "pack.zip")))
    return ctx, plans


def plan_lines(ctx: DesignContext, plans: list[MirrorPlan], settings: ValidationConfig | None = None) -> list[str]:
    """What ``suite validate`` would do, with predictions and simulated route lengths."""
    lines = []
    vanilla_len = {t.id: simulate(ctx.graph, t, settings) for p in plans for t in p.tasks}
    for p in plans:
        changed = [x for x in p.probes if x.purpose == "changed"]
        lines.append(f"{p.id}: {len(changed)} change probes, {len(p.probes) - len(changed)} controls, "
                     f"tasks {', '.join(t.id for t in p.tasks)}")
        for x in p.probes:
            tag = "control" if x.purpose == "control" else ("differs" if x.discriminating else "same   ")
            lines.append(f"  {tag} {x.label()}\n           Vanilla: {x.vanilla.text()}   Mirror: {x.mirror.text()}"
                         + (f"   ({x.mirror.note})" if x.mirror.note else ""))
        for t in p.tasks:
            r = simulate(p.graph, t, settings)
            v = vanilla_len[t.id]
            budget = f", budget {t.budget}" if t.budget else ""
            state = f"{r.actions} actions" if r.solved else f"FAILS: {r.error}"
            lines.append(f"  route {t.id}: {state} (Vanilla {v.actions}{budget})")
    return lines


# ---------------------------------------------------------------------------- running


def run_probe(session: WorldSession, probe: Probe, side: Literal["vanilla", "mirror"], retries: int) -> ProbeRun:
    prediction = probe.vanilla if side == "vanilla" else probe.mirror
    attempt = 0
    while True:
        attempt += 1
        session.reset()
        session.give(probe.give)
        if probe.station:
            session.place_station(probe.station)
        if probe.block:
            session.provide("block", probe.block, 1)
        if probe.entity:
            session.provide("entity", probe.entity, 1)
        result = session.act(probe.skill, probe.args)
        problems = prediction.check(result)
        if not problems or attempt > retries:
            return ProbeRun.of(probe.id, result, problems, attempt)


def run_route(session: WorldSession, graph: WorldGraph, task: TaskSpec, settings: ValidationConfig) -> RouteResult:
    assert session.server is not None
    session.reset()
    result = RouteRunner(graph, session, settings).run_task(task)
    result.world = session.label
    result.milestones = {m: session.server.has_advancement(session.player, m) for m in task.milestones}
    return result


def run_world(cfg: MirrorCraftConfig, label: str, side: Literal["vanilla", "mirror"], *, pack: Path | None,
              pack_files: PackFiles | None, graph: WorldGraph, probes: list[Probe], tasks: list[TaskSpec],
              baseline_log: list[str] | None, secrets: list[str], progress: Progress) -> WorldRun:
    v = cfg.validation
    advancements = sorted({m for t in tasks for m in t.milestones})
    error = None
    for attempt in range(v.session_retries + 1):
        try:
            with WorldSession(cfg, label, pack) as s:
                run = WorldRun(world=label, minecraft=cfg.minecraft.version)
                run.load, run.log = s.load_checks(pack_files, advancements, baseline_log)
                progress(f"{label}: server up ({s.seconds:.0f}s); " + "; ".join(c.line() for c in run.load))
                run.interface = s.interface_hash()
                for i, p in enumerate(probes, 1):
                    pr = run_probe(s, p, side, v.probe_retries)
                    run.probes[p.id] = pr
                    mark = "ok" if not pr.problems else "DISAGREES"
                    progress(f"{label}: probe {i}/{len(probes)} {p.label()} -> {pr.status} {pr.produced or ''} {mark}")
                if v.routes:
                    for t in tasks:
                        r = run_route(s, graph, t, v)
                        run.routes.append(r.to_dict())
                        progress(f"{label}: route {t.id} -> {'solved' if r.solved else 'NOT solved'} in {r.actions} actions"
                                 + (f" ({r.error})" if r.error else ""))
                if v.isolation:
                    run.isolation = s.isolation_checks(secrets)
                run.seconds = s.seconds
                return run
        except EulaNotAccepted:
            raise
        except InfraFault as exc:
            error = f"{type(exc).__name__}: {exc}"
            progress(f"{label}: infrastructure fault (attempt {attempt + 1}): {error.splitlines()[0]}")
    return WorldRun(world=label, minecraft=cfg.minecraft.version, error=error)


# ---------------------------------------------------------------------------- verdicts


def _observed(run: ProbeRun) -> tuple[str, dict[str, int]]:
    return run.status, dict(sorted(run.produced.items()))


def judge(plan: MirrorPlan, vanilla: WorldRun, mirror: WorldRun) -> MirrorValidation:
    hard: list[str] = []
    warn: list[str] = []
    if vanilla.error:
        hard.append(f"the Vanilla world could not be validated: {vanilla.error}")
    if mirror.error:
        hard.append(f"the Mirror world could not be validated: {mirror.error}")
    hard += [f"load: {c.name}: {c.detail}" for c in mirror.load if not c.ok]
    hard += [f"Vanilla load: {c.name}: {c.detail}" for c in vanilla.load if not c.ok]
    warn += [f"startup log: {line}" for line in mirror.log if line.startswith("WARN")]

    paired = []
    for p in plan.probes:
        v, m = vanilla.probes.get(p.id), mirror.probes.get(p.id)
        problems = []
        if v is None or m is None:
            problems.append("not run in both worlds")
        else:
            if v.problems:
                problems.append(f"Vanilla server disagrees with the prediction ({p.vanilla.text()}): {'; '.join(v.problems)}")
            if m.problems:
                problems.append(f"Mirror server disagrees with the prediction ({p.mirror.text()}): {'; '.join(m.problems)}")
            if p.purpose == "control":
                sv, sm = signature(v.as_result(), p.vanilla), signature(m.as_result(), p.mirror)
                if sv != sm:
                    problems.append(f"unchanged action differs between worlds: Vanilla {sv} vs Mirror {sm}")
            elif p.observable and p.discriminating and _observed(v) == _observed(m):
                problems.append(f"the change is not observable on the server: both worlds gave {m.status} {m.produced}")
        if p.purpose == "changed" and p.observable and not p.discriminating:
            warn.append(f"probe {p.label()} does not separate the worlds; the analyzer's observability claim is unchecked")
        hard += [f"probe {p.label()}: {x}" for x in problems]
        paired.append(PairedProbe(id=p.id, purpose=p.purpose, key=p.key, label=p.label(), observable=p.observable,
                                  discriminating=p.discriminating,
                                  predicted={"vanilla": p.vanilla.text(), "mirror": p.mirror.text()},
                                  vanilla=v, mirror=m, problems=problems))

    budgets = {t.id: t.budget for t in plan.tasks}
    for r in mirror.routes:
        if not r["solved"]:
            missing = [k for k, ok in r["milestones"].items() if not ok]
            hard.append(f"route {r['task']}: not completed on the Mirror server ("
                        + (r["error"] or f"advancements not granted: {', '.join(missing)}") + ")")
        elif budgets.get(r["task"]) and r["actions"] > budgets[r["task"]]:
            warn.append(f"route {r['task']}: the scripted route takes {r['actions']} actions, over the budget of {budgets[r['task']]}")
    vanilla_routes = [r for r in vanilla.routes if r["task"] in budgets]
    for r in vanilla_routes:
        if not r["solved"]:
            hard.append(f"route {r['task']}: not completed in the Vanilla world ({r['error'] or 'advancements missing'}); the pair cannot be compared")

    hard += [f"isolation: {c.name}: {c.detail}" for c in mirror.isolation if not c.ok]
    if vanilla.interface and mirror.interface and vanilla.interface != mirror.interface:
        hard.append("isolation: the body offers a different interface in the Mirror world than in Vanilla")

    checks = mirror.load + mirror.isolation
    summary = {
        "probes": len(paired), "probes_ok": sum(not p.problems for p in paired),
        "changed": sum(p.purpose == "changed" for p in paired), "controls": sum(p.purpose == "control" for p in paired),
        "routes": len(mirror.routes), "routes_ok": sum(r["solved"] for r in mirror.routes),
        "route_actions": {r["task"]: r["actions"] for r in mirror.routes},
        "checks": len(checks), "checks_ok": sum(c.ok for c in checks),
    }
    return MirrorValidation(
        mirror=plan.id, pack_sha256=plan.pack_sha256, manifest_hash=plan.manifest.content_hash(),
        minecraft=mirror.minecraft or vanilla.minecraft,
        created_at=_dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        verdict="fail" if hard else "pass", hard_failures=hard, warnings=warn, summary=summary,
        load=mirror.load, isolation=mirror.isolation, probes=paired, routes=mirror.routes,
        vanilla_routes=vanilla_routes, seconds=mirror.seconds,
    )


@dataclass
class SuiteValidation:
    root: Path
    vanilla: WorldRun | None = None
    mirrors: dict[str, MirrorValidation] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(m.verdict == "pass" for m in self.mirrors.values())


def validate_suite(cfg: MirrorCraftConfig, root: Path, ids: list[str] | None = None, *,
                   progress: Progress = lambda _m: None, ctx: DesignContext | None = None) -> SuiteValidation:
    ctx, plans = plan_mirrors(cfg, root, ids, ctx)
    out = SuiteValidation(root=root)
    probes: dict[str, Probe] = {}
    tasks: dict[str, TaskSpec] = {}
    for p in plans:
        for x in p.probes:
            probes.setdefault(x.id, x)
        for t in p.tasks:
            tasks.setdefault(t.id, t)
    progress(f"Vanilla: {len(probes)} probes, routes for {', '.join(tasks)}")
    vanilla = run_world(cfg, "vanilla", "vanilla", pack=None, pack_files=None, graph=ctx.graph,
                        probes=list(probes.values()), tasks=list(tasks.values()), baseline_log=None,
                        secrets=[s for p in plans for s in p.secrets()], progress=progress)
    out.vanilla = vanilla
    for p in plans:
        mirror = run_world(cfg, p.id, "mirror", pack=p.pack, pack_files=p.graph.view.pack, graph=p.graph,
                           probes=p.probes, tasks=p.tasks, baseline_log=vanilla.log, secrets=p.secrets(),
                           progress=progress)
        result = judge(p, vanilla, mirror)
        out.mirrors[p.id] = result
        (root / "mirrors" / p.id / "validation.json").write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        for line in result.lines():
            progress(line)
    write_summary(root, cfg, vanilla, out.mirrors)
    from mirrorcraft.design.suite import finalize_suite

    finalize_suite(root)
    return out


def write_summary(root: Path, cfg: MirrorCraftConfig, vanilla: WorldRun, results: dict[str, MirrorValidation]) -> None:
    path = root / "validation.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    mirrors = dict(old.get("mirrors", {}))
    for mid, r in results.items():
        mirrors[mid] = {"verdict": r.verdict, "pack_sha256": r.pack_sha256, "created_at": r.created_at,
                        "hard_failures": len(r.hard_failures), "warnings": len(r.warnings), "summary": r.summary}
    data = {
        "schema_version": SCHEMA, "minecraft": cfg.minecraft.version,
        "world": str(cfg.validation.world) if cfg.validation.world else f"fresh {cfg.validation.level_type}",
        "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "vanilla": vanilla.model_dump(mode="json", exclude={"probes"}),
        "mirrors": dict(sorted(mirrors.items())),
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_validation(mdir: Path) -> MirrorValidation | None:
    try:
        return MirrorValidation.model_validate_json((mdir / "validation.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
