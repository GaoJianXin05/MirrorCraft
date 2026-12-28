"""Vanilla game data, extracted from the official server jar by its own data generator.

This module only loads the raw files; :mod:`mirrorcraft.rules.view` interprets recipes, tags
and loot tables (for vanilla alone or with a datapack laid over it).

The generator (``net.minecraft.data.Main``) writes every vanilla recipe, loot table, tag and
advancement plus registry and world-generation reports. This is the ground truth that rule
compilers edit and that the Designer/Judge read, so no hand-copied tables are needed and any
version the jar supports works the same way.

    mirrorcraft rules vanilla            # once per version; cached under <cache>/vanilla/<version>
"""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path
from typing import Any

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import MirrorCraftError
from mirrorcraft.core.hashing import sha256_file
from mirrorcraft.server.jar import bundler_repo_dir, default_cache_dir, resolve_jar

MARKER = ".complete.json"
BLOCKINFO = "blockinfo.json"
BLOCKINFO_SCRIPT = Path(__file__).resolve().parents[3] / "env" / "src" / "tools" / "blockinfo.js"

KNOWN_PACK_FORMATS = {"1.17": 7, "1.17.1": 7, "1.18": 8, "1.18.1": 8, "1.18.2": 9, "1.19": 10, "1.19.1": 10, "1.19.2": 10, "1.19.3": 10, "1.19.4": 12}
"""Fallback when the extraction marker has no pack format (read from the jar's version.json)."""


class VanillaDataMissing(MirrorCraftError):
    """Vanilla data has not been extracted for this version yet."""


def vanilla_dir(version: str, cache_dir: Path | None = None) -> Path:
    return (cache_dir or default_cache_dir()) / "vanilla" / version


def extract_vanilla(cfg: MirrorCraftConfig, *, force: bool = False, timeout_s: float = 900) -> Path:
    """Run the data generator once and cache its output; returns the data directory."""
    mc = cfg.minecraft
    target = vanilla_dir(mc.version, mc.cache_dir)
    if (target / MARKER).is_file() and not force:
        return target
    jar = resolve_jar(cfg)
    work = target.with_name(target.name + ".partial")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    repo = bundler_repo_dir(mc.version, mc.cache_dir)
    repo.mkdir(parents=True, exist_ok=True)
    cmd = [
        mc.java,
        f"-Xmx{mc.memory}",
        f"-DbundlerRepoDir={repo}",
        "-DbundlerMainClass=net.minecraft.data.Main",
        "-jar",
        str(jar),
        "--server",
        "--reports",
        "--output",
        str(work / "generated"),
    ]
    try:
        proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True, errors="replace", timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MirrorCraftError(f"data generator failed to run: {exc}") from exc
    generated = work / "generated"
    if proc.returncode != 0 or not (generated / "data" / "minecraft" / "recipes").is_dir():
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-20:])
        raise MirrorCraftError(f"data generator exited with {proc.returncode}:\n{tail}")
    (generated / BLOCKINFO).write_text(_block_info(cfg), encoding="utf-8")
    marker = {"version": mc.version, "jar_sha256": sha256_file(jar)}
    pack_format = _jar_pack_format(repo, mc.version)
    if pack_format is not None:
        marker["pack_format"] = pack_format
    (generated / MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")
    shutil.rmtree(target, ignore_errors=True)
    generated.replace(target)
    shutil.rmtree(work, ignore_errors=True)
    return target


def _jar_pack_format(repo: Path, version: str) -> int | None:
    """Data pack format from the unbundled server jar's version.json."""
    found: list[int] = []
    for jar in sorted((repo / "versions").rglob("*.jar")):
        try:
            with zipfile.ZipFile(jar) as zf:
                info = json.loads(zf.read("version.json"))
        except (OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError):
            continue
        pv = info.get("pack_version")
        data = pv.get("data") if isinstance(pv, dict) else pv
        if data is None:
            continue
        if info.get("id") == version:
            return int(data)
        found.append(int(data))
    return found[0] if len(found) == 1 else None


def _block_info(cfg: MirrorCraftConfig) -> str:
    """Hard-coded block properties (e.g. which blocks need a correct tool) from minecraft-data."""
    try:
        proc = subprocess.run(
            [cfg.env.node, str(BLOCKINFO_SCRIPT), cfg.minecraft.version],
            capture_output=True, text=True, errors="replace", timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MirrorCraftError(f"could not run node for block info: {exc}") from exc
    if proc.returncode != 0:
        raise MirrorCraftError(f"block info export failed: {proc.stderr.strip()}")
    return proc.stdout


def _strip(ns_id: str) -> str:
    return ns_id[10:] if ns_id.startswith("minecraft:") else ns_id


def _load_tree(root: Path) -> dict[str, Any]:
    """``{relative id without .json: parsed json}`` for every file under root."""
    out: dict[str, Any] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.rglob("*.json")):
        key = path.relative_to(root).with_suffix("").as_posix()
        out[key] = json.loads(path.read_text(encoding="utf-8"))
    return out


class VanillaData:
    """Read-only index over the extracted vanilla data (ids are written without ``minecraft:``)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        if not (self.root / MARKER).is_file():
            raise VanillaDataMissing(f"no extracted vanilla data at {self.root}; run `mirrorcraft rules vanilla`")
        self.data = self.root / "data" / "minecraft"
        self.reports = self.root / "reports"

    @classmethod
    def for_config(cls, cfg: MirrorCraftConfig) -> VanillaData:
        return cls(vanilla_dir(cfg.minecraft.version, cfg.minecraft.cache_dir))

    @cached_property
    def block_info(self) -> dict[str, dict[str, Any]]:
        """Per-block hard-coded properties: requires_tool, hardness, diggable, solid."""
        path = self.root / BLOCKINFO
        if not path.is_file():
            raise VanillaDataMissing(f"{path} is missing; rerun `mirrorcraft rules vanilla --force`")
        return json.loads(path.read_text(encoding="utf-8"))["blocks"]

    @cached_property
    def marker(self) -> dict[str, Any]:
        return json.loads((self.root / MARKER).read_text(encoding="utf-8"))

    @property
    def version(self) -> str:
        return self.marker["version"]

    @property
    def pack_format(self) -> int:
        if "pack_format" in self.marker:
            return int(self.marker["pack_format"])
        if self.version in KNOWN_PACK_FORMATS:
            return KNOWN_PACK_FORMATS[self.version]
        raise VanillaDataMissing(f"unknown data pack format for {self.version}; rerun `mirrorcraft rules vanilla --force`")

    # ------------------------------------------------------------------ registries

    @cached_property
    def _registries(self) -> dict[str, Any]:
        return json.loads((self.reports / "registries.json").read_text(encoding="utf-8"))

    def registry(self, name: str) -> list[str]:
        entries = self._registries[f"minecraft:{name}"]["entries"]
        return sorted(_strip(k) for k in entries)

    @cached_property
    def items(self) -> frozenset[str]:
        return frozenset(self.registry("item"))

    @cached_property
    def blocks(self) -> frozenset[str]:
        return frozenset(self.registry("block"))

    @cached_property
    def entities(self) -> frozenset[str]:
        return frozenset(self.registry("entity_type"))

    # ------------------------------------------------------------------ data files

    @cached_property
    def recipes(self) -> dict[str, dict[str, Any]]:
        return _load_tree(self.data / "recipes")

    @cached_property
    def loot_tables(self) -> dict[str, dict[str, Any]]:
        return _load_tree(self.data / "loot_tables")

    @cached_property
    def advancements(self) -> dict[str, dict[str, Any]]:
        return _load_tree(self.data / "advancements")

    @cached_property
    def raw_tags(self) -> dict[str, dict[str, Any]]:
        return _load_tree(self.data / "tags")

    def tag_kinds(self) -> list[str]:
        return sorted({k.split("/", 1)[0] for k in self.raw_tags})

    def tag(self, kind: str, name: str) -> frozenset[str]:
        """Resolved members of a tag (nested tags expanded), e.g. ``tag('items', 'planks')``."""
        return frozenset(self._resolve_tag(kind, _strip(name.lstrip("#")), ()))

    def _resolve_tag(self, kind: str, name: str, seen: tuple[str, ...]) -> Iterator[str]:
        data = self.raw_tags.get(f"{kind}/{name}")
        if data is None:
            raise KeyError(f"unknown {kind} tag {name!r}")
        for value in data.get("values", []):
            ref = value["id"] if isinstance(value, dict) else value
            if ref.startswith("#"):
                inner = _strip(ref[1:])
                if inner not in seen:
                    yield from self._resolve_tag(kind, inner, (*seen, name))
            else:
                yield _strip(ref)

    def tags_containing(self, kind: str, member: str) -> list[str]:
        out = []
        for key in self.raw_tags:
            k, _, name = key.partition("/")
            if k == kind and member in self.tag(kind, name):
                out.append(name)
        return sorted(out)
