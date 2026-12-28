"""Batch generation of a Mirror suite: design, check, compile and freeze N rule packs.

Layout of ``<suite.output_dir>/<suite.id>/``::

    suite.json              settings used (tasks, seed, designer, world profile, policy)
    index.json              one row per Mirror: hashes, changed actions, tasks
    suite.lock.json         content hashes of every pack and manifest (frozen benchmark)
    mirrors/<id>/manifest.json   the rule spec (editable, reviewable)
    mirrors/<id>/pack.zip        compiled datapack (deterministic bytes)
    mirrors/<id>/report.json     static analysis report
    mirrors/<id>/sheet.md        human-readable rule sheet
    mirrors/<id>/design_log.json designer rounds (LLM prompts/responses, rejections)
    mirrors/<id>/validation.json on-server validation (``suite validate``; dropped when the pack changes)
    validation.json         summary of the latest on-server validation

Generation is resumable: existing Mirrors are kept and only missing ones are designed.
Per-Mirror seeds derive from (suite seed, suite id, mirror id), so a Mirror does not depend
on how many others were generated before it.
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.hashing import hash_obj, sha256_file
from mirrorcraft.core.lockfile import Lockfile
import mirrorcraft.design  # noqa: F401  (registers the built-in designers)
from mirrorcraft.design.context import DESIGNERS, DesignContext, DesignFailed, Evaluation
from mirrorcraft.rules.analyze import StaticReport
from mirrorcraft.rules.manifest import ManifestError, RuleManifest
from mirrorcraft.rules.sheet import render_sheet


def mirror_ids(n: int, fmt: str = "m{index:03d}") -> list[str]:
    return [fmt.format(index=i) for i in range(1, n + 1)]


def mirror_theme(cfg: MirrorCraftConfig, index: int) -> str:
    themes = cfg.suite.themes
    return themes[(index - 1) % len(themes)] if themes else ""


def mirror_seed(cfg: MirrorCraftConfig, mirror_id: str) -> int:
    return int(hash_obj([cfg.suite.seed, cfg.suite.id, mirror_id], 15), 16)


def write_mirror(mdir: Path, ev: Evaluation, log: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Write one Mirror's files; returns its index row."""
    assert ev.compiled is not None and ev.report is not None
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "validation.json").unlink(missing_ok=True)  # it validated the previous pack
    ev.manifest.save(mdir / "manifest.json")
    pack = ev.compiled.write_zip(mdir / "pack.zip")
    pack_sha = sha256_file(pack)
    (mdir / "report.json").write_text(ev.report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (mdir / "sheet.md").write_text(render_sheet(ev.manifest, ev.report, pack_sha256=pack_sha), encoding="utf-8")
    if log is not None:
        (mdir / "design_log.json").write_text(json.dumps(log, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return index_row(ev.manifest, ev.report, pack_sha)


def index_row(manifest: RuleManifest, report: StaticReport, pack_sha: str) -> dict[str, Any]:
    return {
        "id": manifest.id,
        "content_hash": manifest.content_hash(),
        "pack_sha256": pack_sha,
        "selected_tasks": manifest.selected_tasks,
        "designer": manifest.provenance.get("designer"),
        "changes": len(manifest.changes),
        "changed_actions": sorted(c.key for c in report.changes),
        "verdict": report.verdict,
        "warnings": len(report.warnings),
    }


def _load_existing(mdir: Path) -> tuple[RuleManifest, StaticReport, str] | None:
    try:
        manifest = RuleManifest.load(mdir / "manifest.json")
        report = StaticReport.model_validate_json((mdir / "report.json").read_text(encoding="utf-8"))
        pack_sha = sha256_file(mdir / "pack.zip")
    except (OSError, ValueError, ManifestError):
        return None
    return manifest, report, pack_sha


@dataclass
class SuiteResult:
    root: Path
    rows: list[dict[str, Any]] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def build_suite(
    cfg: MirrorCraftConfig,
    *,
    ctx: DesignContext | None = None,
    designer: str | None = None,
    count: int | None = None,
    resume: bool = True,
    progress: Callable[[str], None] = lambda _msg: None,
) -> SuiteResult:
    suite = cfg.suite
    root = Path(suite.output_dir) / suite.id
    ctx = ctx or DesignContext(cfg)
    designer_name = designer or suite.designer
    impl = DESIGNERS.get(designer_name)(ctx)
    ids = mirror_ids(count or suite.mirrors, suite.id_format)
    result = SuiteResult(root=root)
    avoid: set[frozenset[str]] = set()
    usage: dict[str, int] = {}

    def note(manifest: RuleManifest, row: dict[str, Any], report: StaticReport) -> None:
        remember = getattr(impl, "remember", None)
        if remember is not None:
            remember(manifest.id, Evaluation(manifest, report=report))
        avoid.add(frozenset(row["changed_actions"]))
        for c in manifest.changes:
            for t in c.targets:
                usage[t] = usage.get(t, 0) + 1
        result.rows.append(row)

    root.mkdir(parents=True, exist_ok=True)
    settings = {
        "id": suite.id,
        "minecraft": cfg.minecraft.version,
        "pack_format": ctx.vanilla.pack_format,
        "tasks": [t.model_dump() for t in ctx.tasks],
        "suite": suite.model_dump(mode="json"),
        "rules": cfg.rules.model_dump(mode="json"),
        "designer": designer_name,
        "llm": {"provider": cfg.llm.provider, "model": cfg.llm.model, "temperature": cfg.llm.temperature}
        if designer_name == "llm" else None,
    }
    (root / "suite.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

    for index, mid in enumerate(ids, 1):
        mdir = root / "mirrors" / mid
        existing = _load_existing(mdir) if resume else None
        if existing is not None:
            manifest, report, pack_sha = existing
            note(manifest, index_row(manifest, report, pack_sha), report)
            result.kept.append(mid)
            continue
        progress(f"{mid}: designing ({designer_name})")
        try:
            res = impl.design(mid, seed=mirror_seed(cfg, mid), avoid=avoid, usage=usage, theme=mirror_theme(cfg, index))
        except DesignFailed as exc:
            result.failed[mid] = str(exc)
            progress(f"{mid}: FAILED - {exc}")
            continue
        ev = res.evaluation
        ev.manifest.provenance.setdefault("created_at", _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"))
        row = write_mirror(mdir, ev, res.log)
        note(ev.manifest, row, ev.report)
        result.created.append(mid)
        progress(f"{mid}: {len(ev.manifest.changes)} changes, {len(ev.report.changes) if ev.report else 0} changed actions (attempt {res.attempts})")

    finalize_suite(root, result.rows)
    return result


def finalize_suite(root: Path, rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Write index.json and suite.lock.json (rows default to every complete Mirror on disk)."""
    if rows is None:
        rows = []
        for mdir in sorted((root / "mirrors").glob("*")):
            existing = _load_existing(mdir)
            if existing is not None:
                rows.append(index_row(*existing))
    artifacts: dict[str, tuple[Path, str]] = {}
    for row in rows:
        mdir = root / "mirrors" / row["id"]
        artifacts[f"{row['id']}/pack"] = (mdir / "pack.zip", "datapack")
        artifacts[f"{row['id']}/manifest"] = (mdir / "manifest.json", "manifest")
        row["validation"] = validation_state(mdir, row["pack_sha256"])
        if row["validation"] in {"pass", "fail"}:
            artifacts[f"{row['id']}/validation"] = (mdir / "validation.json", "validation")
    (root / "index.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    if (root / "suite.json").is_file():
        artifacts["suite"] = (root / "suite.json", "config")
    if (root / "validation.json").is_file():
        artifacts["validation"] = (root / "validation.json", "validation")
    Lockfile.build(artifacts, root).save(root / "suite.lock.json")
    return rows


def validation_state(mdir: Path, pack_sha: str) -> str | None:
    """``pass``/``fail`` from the Mirror's on-server validation, ``stale`` if it validated a
    different pack, ``None`` if it was never validated."""
    path = mdir / "validation.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "stale"
    if data.get("pack_sha256") != pack_sha:
        return "stale"
    return "pass" if data.get("verdict") == "pass" else "fail"
