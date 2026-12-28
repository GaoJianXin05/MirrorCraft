"""Deterministic zip archives: the same files always give byte-identical archives.

Datapacks are frozen and hashed as zips, so entry order, timestamps and permissions are
fixed instead of taken from the file system.
"""

from __future__ import annotations

import zipfile
from collections.abc import Mapping
from pathlib import Path

FIXED_DATE = (1980, 1, 1, 0, 0, 0)


def write_zip(files: Mapping[str, bytes | str], dst: Path) -> Path:
    """Write ``{posix path: content}`` to ``dst`` in sorted order with fixed metadata."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in sorted(files):
            if name.startswith("/") or ".." in name.split("/") or "\\" in name:
                raise ValueError(f"unsafe archive path {name!r}")
            data = files[name]
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data.encode("utf-8") if isinstance(data, str) else data)
    tmp.replace(dst)
    return dst


def read_directory(src: Path) -> dict[str, bytes]:
    """All regular files under ``src`` as ``{posix relative path: bytes}``."""
    src = Path(src)
    return {p.relative_to(src).as_posix(): p.read_bytes() for p in sorted(src.rglob("*")) if p.is_file()}


def zip_directory(src: Path, dst: Path) -> Path:
    return write_zip(read_directory(src), dst)


def read_zip(src: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(src) as zf:
        return {i.filename: zf.read(i) for i in zf.infolist() if not i.is_dir()}
