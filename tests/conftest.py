from __future__ import annotations

import sys
from pathlib import Path

import pytest

from mirrorcraft.core.config import MirrorCraftConfig

FAKES = Path(__file__).resolve().parent / "fakes"
FAKE_SERVER = FAKES / "fake_server.py"
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FAKES))


def fake_server_config(tmp_path: Path, **server: object) -> MirrorCraftConfig:
    return MirrorCraftConfig.model_validate(
        {
            "minecraft": {
                "launch": [sys.executable, str(FAKE_SERVER)],
                "accept_eula": True,
                "startup_timeout_s": 30,
                "stop_timeout_s": 10,
            },
            "server": {"instances_dir": str(tmp_path / "servers"), **server},
        }
    )


@pytest.fixture
def fake_cfg(tmp_path: Path) -> MirrorCraftConfig:
    return fake_server_config(tmp_path)


def make_zip_datapack(path: Path, *, with_meta: bool = True) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w") as zf:
        if with_meta:
            zf.writestr("pack.mcmeta", '{"pack": {"pack_format": 10, "description": "test"}}')
        zf.writestr("data/test/recipes/x.json", "{}")
    return path


def make_dir_datapack(path: Path) -> Path:
    (path / "data").mkdir(parents=True)
    (path / "pack.mcmeta").write_text('{"pack": {"pack_format": 10, "description": "test"}}', encoding="utf-8")
    return path
