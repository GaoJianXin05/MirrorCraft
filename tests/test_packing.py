"""Deterministic zip packing."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from mirrorcraft.core.hashing import sha256_file
from mirrorcraft.core.packing import read_zip, write_zip, zip_directory


def test_same_files_same_bytes(tmp_path: Path) -> None:
    files = {"pack.mcmeta": '{"pack": {}}', "data/minecraft/recipes/a.json": b"{}"}
    a = write_zip(files, tmp_path / "a.zip")
    time.sleep(1.1)  # a different wall-clock time must not change the archive
    b = write_zip(dict(reversed(list(files.items()))), tmp_path / "b.zip")
    assert sha256_file(a) == sha256_file(b)
    assert read_zip(a) == {"data/minecraft/recipes/a.json": b"{}", "pack.mcmeta": b'{"pack": {}}'}


def test_zip_directory_round_trip(tmp_path: Path) -> None:
    src = tmp_path / "pack"
    (src / "data" / "x").mkdir(parents=True)
    (src / "pack.mcmeta").write_text("{}", encoding="utf-8")
    (src / "data" / "x" / "y.json").write_text("[]", encoding="utf-8")
    out = zip_directory(src, tmp_path / "pack.zip")
    assert read_zip(out) == {"data/x/y.json": b"[]", "pack.mcmeta": b"{}"}


@pytest.mark.parametrize("bad", ["../x", "/abs", "a\\b"])
def test_unsafe_names(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        write_zip({bad: b""}, tmp_path / "x.zip")
