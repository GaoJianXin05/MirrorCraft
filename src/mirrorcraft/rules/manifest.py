"""Rule manifests: the editable spec of one Mirror rule set, and its compilation to a datapack.

A manifest lists interpretable changes (operator + target + parameters + rationale). It is
what designers produce, what humans review, and what gets compiled into a deterministic
datapack zip. The schema follows the Designer output of the paper's Appendix F (``spec``)::

    schema_version: "1.0"
    kind: mirror
    id: m001
    design_summary: Iron and copper trade places in smelting ...
    selected_tasks: [iron_armor, diamond]
    changes:
      - op: recipe_output
        target: iron_ingot_from_smelting_raw_iron
        params: {item: copper_ingot}
        rationale: ...
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mirrorcraft.core.errors import MirrorCraftError
from mirrorcraft.core.hashing import hash_obj
from mirrorcraft.core.packing import write_zip
from mirrorcraft.rules.vanilla import VanillaData
from mirrorcraft.rules.operators import OPERATORS, OperatorError, PackBuilder, get_operator
from mirrorcraft.rules.view import DataView, PackFiles, short_id

_PACK_FILE = re.compile(r"^data/([a-z0-9_.-]+)/(recipes|loot_tables)/(.+)\.json$")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class ManifestError(MirrorCraftError):
    """A manifest is malformed or one of its changes cannot be compiled."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message + ("".join(f"\n  - {p}" for p in problems) if problems else ""))
        self.problems = problems or []


class ChangeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = ""
    op: str
    target: str | list[str]
    """One target, or several that follow the same rule (e.g. every planks recipe)."""
    params: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""

    @field_validator("target")
    @classmethod
    def _target(cls, v: str | list[str]) -> str | list[str]:
        def norm(t: str) -> str:
            t = t.strip()
            return t[10:] if t.startswith("minecraft:") else t

        if isinstance(v, list):
            if not v:
                raise ValueError("target list must not be empty")
            out = [norm(t) for t in v]
            if len(set(out)) != len(out):
                raise ValueError("target list has duplicates")
            return out[0] if len(out) == 1 else out
        return norm(v)

    @property
    def targets(self) -> list[str]:
        return list(self.target) if isinstance(self.target, list) else [self.target]

    def key(self) -> tuple[str, str, str]:
        return (self.op, json.dumps(self.target), json.dumps(self.params, sort_keys=True))

    def label(self) -> str:
        t = self.targets
        return f"{self.op} {t[0]}" + (f" +{len(t) - 1} more" if len(t) > 1 else "")

    def actions(self) -> list[str]:
        """Transition keys this change may affect (used to check it as one rule)."""
        from mirrorcraft.rules.operators import OPERATORS, get_operator

        kind = get_operator(self.op).target_kind if self.op in OPERATORS else None
        out: list[str] = []
        for t in self.targets:
            if kind == "recipe":
                out += [f"craft:{t}", f"process:{t}"]
            elif kind == "loot_table" and t.startswith("blocks/"):
                out.append(f"mine:{t[7:]}")
            elif kind == "loot_table" and t.startswith("entities/"):
                out.append(f"attack:{t[9:]}")
            elif kind == "block":
                out.append(f"mine:{t}")
        return out


class RuleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    kind: Literal["mirror"] = "mirror"
    id: str
    design_summary: str = ""
    selected_tasks: list[str] = Field(default_factory=list)
    changes: list[ChangeSpec] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    """Who/what designed it (designer, seed, model, rounds); not part of the content hash."""

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _SLUG.match(v):
            raise ValueError("id must be 1-64 letters, digits, _ . - (starting with a letter or digit)")
        return v

    @model_validator(mode="after")
    def _ids(self) -> RuleManifest:
        for i, c in enumerate(self.changes, 1):
            if not c.id:
                c.id = f"c{i}"
        ids = [c.id for c in self.changes]
        if len(set(ids)) != len(ids):
            raise ValueError("change ids must be distinct")
        return self

    def content_hash(self, length: int = 16) -> str:
        """Hash of what the pack does (tasks + changes); summaries and provenance excluded."""
        return hash_obj(
            {
                "kind": self.kind,
                "tasks": sorted(self.selected_tasks),
                "changes": [[c.op, c.target, c.params] for c in self.changes],
            },
            length,
        )

    def rule_groups(self):  # type: ignore[no-untyped-def]
        """One analysis rule per change (see :func:`mirrorcraft.rules.analyze.analyze`)."""
        from mirrorcraft.rules.analyze import RuleGroup

        return [RuleGroup(id=c.id, label=c.label(), actions=c.actions()) for c in self.changes]

    # ------------------------------------------------------------------ io

    @classmethod
    def from_data(cls, data: Any) -> RuleManifest:
        if isinstance(data, dict) and isinstance(data.get("spec"), dict) and "changes" not in data:
            # a full Designer response: {design_summary, resolved_feedback, spec: {...}}
            data = {
                "id": data.get("id") or data["spec"].get("id") or "draft",
                "design_summary": data.get("design_summary", ""),
                **{k: v for k, v in data["spec"].items() if k in ("selected_tasks", "changes")},
            }
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise ManifestError(f"invalid rule manifest: {exc}") from exc

    @classmethod
    def load(cls, path: Path) -> RuleManifest:
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
        except (OSError, json.JSONDecodeError, yaml.YAMLError) as exc:
            raise ManifestError(f"cannot read manifest {path}: {exc}") from exc
        return cls.from_data(data)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")


@dataclass
class CompiledPack:
    manifest: RuleManifest
    files: dict[str, bytes]
    """Every file of the datapack, including pack.mcmeta."""
    touched: dict[str, list[str]] = field(default_factory=dict)
    """change id -> pack files it wrote."""

    def pack_files(self) -> PackFiles:
        return PackFiles(self.files)

    def view(self, vanilla: VanillaData) -> DataView:
        return DataView(vanilla, self.pack_files())

    def rule_groups(self):  # type: ignore[no-untyped-def]
        """One analysis rule per change, with the actions behind every file it wrote."""
        from mirrorcraft.rules.analyze import RuleGroup

        groups = []
        for c in self.manifest.changes:
            actions = set(c.actions())
            for path in self.touched.get(c.id, []):
                m = _PACK_FILE.match(path)
                if not m:
                    continue
                ns, kind, rel = m.groups()
                rid = rel if ns == "minecraft" else f"{ns}:{rel}"
                if kind == "recipes":
                    actions |= {f"craft:{rid}", f"process:{rid}"}
                elif rel.startswith("blocks/"):
                    actions.add(f"mine:{rel[7:]}")
                elif rel.startswith("entities/"):
                    actions.add(f"attack:{rel[9:]}")
            groups.append(RuleGroup(id=c.id, label=c.label(), actions=sorted(actions)))
        return groups

    def write_zip(self, dst: Path) -> Path:
        write_zip(self.files, dst)
        return Path(dst)


def _dump(data: Any) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def target_names(target: str) -> dict[str, str]:
    """Placeholders for per-target parameters: ``{name}`` and ``{prefix}``.

    ``blocks/oak_log`` gives name ``oak_log`` and prefix ``oak``, so one rule
    ``{target: [blocks/oak_log, blocks/birch_log], params: {item: "{prefix}_planks"}}`` makes
    every log drop its matching planks.
    """
    name = target.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return {"name": name, "prefix": name.rsplit("_", 1)[0] if "_" in name else name}


def _fill(value: Any, names: dict[str, str]) -> Any:
    if isinstance(value, str) and "{" in value:
        for k, v in names.items():
            value = value.replace("{" + k + "}", v)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, names) for v in value]
    return value


def validate_change(
    change: ChangeSpec, view: DataView, allowed_ops: list[str] | None = None, target: str | None = None
) -> BaseModel:
    """Check operator and parameters (with placeholders filled for ``target``)."""
    if allowed_ops is not None and change.op not in allowed_ops:
        raise OperatorError(f"operator {change.op!r} is not allowed here (allowed: {', '.join(allowed_ops)})")
    if change.op not in OPERATORS:
        raise OperatorError(f"unknown operator {change.op!r} (available: {', '.join(OPERATORS.names())})")
    op = get_operator(change.op)
    params = _fill(change.params, target_names(target or change.targets[0]))
    try:
        validated = op.Params.model_validate(params)
    except ValidationError as exc:
        errs = "; ".join(f"{'.'.join(str(x) for x in e['loc']) or 'params'}: {e['msg']}" for e in exc.errors())
        raise OperatorError(f"bad params for {change.op}: {errs}") from None
    unknown = sorted({i for i in op.items(validated) if short_id(i) not in view.items})
    if unknown:
        raise OperatorError(f"unknown item(s) {', '.join(unknown)} (not in the {view.vanilla.version} item registry)")
    return validated


def compile_manifest(
    manifest: RuleManifest,
    vanilla: VanillaData,
    *,
    allowed_ops: list[str] | None = None,
    description: str | None = None,
) -> CompiledPack:
    """Apply every change in order to a working copy of vanilla data; raise with all problems."""
    view = DataView(vanilla)
    builder = PackBuilder(view)
    problems: list[str] = []
    touched: dict[str, list[str]] = {}
    for change in manifest.changes:
        before = {k: json.dumps(v, sort_keys=True) for k, v in builder.files.items()}
        for target in change.targets:
            try:
                params = validate_change(change, view, allowed_ops, target)
                op = get_operator(change.op)
                op.check_target(view, target)
                op.apply(builder, target, params)
            except OperatorError as exc:
                problems.append(f"{change.id} ({change.op} {target}): {exc}")
        touched[change.id] = sorted(k for k, v in builder.files.items() if before.get(k) != json.dumps(v, sort_keys=True))
    if problems:
        raise ManifestError(f"manifest {manifest.id} does not compile", problems)
    files = {path: _dump(data) for path, data in sorted(builder.files.items())}
    files["pack.mcmeta"] = _dump(
        {"pack": {"pack_format": vanilla.pack_format, "description": description or f"MirrorCraft rules {manifest.id}"}}
    )
    return CompiledPack(manifest=manifest, files=files, touched=touched)
