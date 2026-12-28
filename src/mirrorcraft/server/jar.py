"""Server jar resolution and (explicit, user-triggered) download from Mojang.

Nothing here downloads implicitly: :func:`resolve_jar` only looks at disk and
tells the user how to fetch a jar; :func:`fetch_server_jar` is only called by
``mirrorcraft server fetch``.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import JarNotFound

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

Opener = Callable[[str], IO[bytes]]


def default_cache_dir() -> Path:
    env = os.environ.get("MIRRORCRAFT_CACHE")
    return Path(env) if env else Path.home() / ".cache" / "mirrorcraft"


def cached_jar_path(version: str, cache_dir: Path | None = None) -> Path:
    return (cache_dir or default_cache_dir()) / "servers" / version / "server.jar"


def bundler_repo_dir(version: str, cache_dir: Path | None = None) -> Path:
    """Shared extraction directory for the server bundler (1.18+ jars).

    Without it every instance unpacks ~60 MB of ``libraries/`` and ``versions/``
    into its own directory on each start. Warm it up with one start before
    launching many instances in parallel.
    """
    return (cache_dir or default_cache_dir()) / "bundler" / version


def resolve_jar(cfg: MirrorCraftConfig) -> Path:
    mc = cfg.minecraft
    if mc.server_jar is not None:
        if not mc.server_jar.is_file():
            raise JarNotFound(f"minecraft.server_jar points to a missing file: {mc.server_jar}")
        return mc.server_jar.resolve()
    path = cached_jar_path(mc.version, mc.cache_dir)
    if path.is_file():
        return path
    raise JarNotFound(
        f"no server jar for Minecraft {mc.version} at {path}. Run "
        f"`mirrorcraft server fetch --version {mc.version}` to download the official jar "
        "from Mojang, or set minecraft.server_jar to an existing jar."
    )


def _read_json(opener: Opener, url: str) -> Any:
    with opener(url) as resp:
        return json.loads(resp.read().decode("utf-8"))


def server_download_info(version: str, opener: Opener = urllib.request.urlopen) -> dict[str, Any]:
    """Return ``{"url", "sha1", "size"}`` of the official server jar for ``version``."""
    manifest = _read_json(opener, MANIFEST_URL)
    entry = next((v for v in manifest.get("versions", []) if v.get("id") == version), None)
    if entry is None:
        raise JarNotFound(f"Minecraft version {version!r} is not in Mojang's version manifest")
    details = _read_json(opener, entry["url"])
    server = details.get("downloads", {}).get("server")
    if not server:
        raise JarNotFound(f"Mojang publishes no server jar for {version!r}")
    return {"url": server["url"], "sha1": server["sha1"], "size": server.get("size")}


def fetch_server_jar(
    version: str,
    cache_dir: Path | None = None,
    opener: Opener = urllib.request.urlopen,
) -> Path:
    info = server_download_info(version, opener)
    target = cached_jar_path(version, cache_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    digest = hashlib.sha1()
    with opener(info["url"]) as resp, tmp.open("wb") as out:
        for block in iter(lambda: resp.read(1 << 20), b""):
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != info["sha1"]:
        tmp.unlink(missing_ok=True)
        raise JarNotFound(f"sha1 mismatch for server {version}: expected {info['sha1']}, got {digest.hexdigest()}")
    os.replace(tmp, target)
    return target
