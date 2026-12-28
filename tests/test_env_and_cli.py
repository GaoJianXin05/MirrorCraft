from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from conftest import FAKE_SERVER, REPO
from mirrorcraft.cli import main
from mirrorcraft.env.client import EnvClient, EnvDied, EnvError

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


# --------------------------------------------------------------------------- env client


@needs_node
def test_env_ping_and_errors() -> None:
    with EnvClient() as env:
        info = env.call("ping")
        assert info["pong"] is True and info["name"] == "mirrorcraft-env"
        with pytest.raises(EnvError) as exc:
            env.call("no_such_method")
        assert exc.value.code == -32601
        with pytest.raises(EnvError) as exc:
            env.call("observe")
        assert exc.value.code == -32010  # not connected
        with pytest.raises(EnvError) as exc:
            env.call("connect", {"port": "nope"})
        assert exc.value.code == -32602
    with pytest.raises(EnvDied):
        env.call("ping")


def test_env_missing_script(tmp_path: Path) -> None:
    with pytest.raises(EnvDied, match="not found"):
        EnvClient(script=tmp_path / "missing.js").start()


# --------------------------------------------------------------------------- cli


def _fake_config_file(tmp_path: Path) -> Path:
    path = tmp_path / "fake.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "minecraft": {
                    "launch": [sys.executable, str(FAKE_SERVER)],
                    "accept_eula": True,
                    "startup_timeout_s": 30,
                    "stop_timeout_s": 10,
                },
                "server": {"instances_dir": str(tmp_path / "servers")},
            }
        ),
        encoding="utf-8",
    )
    return path


def test_cli_config_show_with_preset_and_override() -> None:
    result = CliRunner().invoke(
        main, ["-c", str(REPO / "presets" / "paper" / "config.yaml"), "--set", "llm.model=x", "config", "show"]
    )
    assert result.exit_code == 0, result.output
    shown = yaml.safe_load(result.output)
    assert shown["controls"]["xp_level"] == 100 and shown["llm"]["model"] == "x"


def test_cli_reports_config_errors() -> None:
    result = CliRunner().invoke(main, ["--set", "llm.nope=1", "config", "show"])
    assert result.exit_code != 0 and "nope" in result.output


def test_cli_server_up(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, ["-c", str(_fake_config_file(tmp_path)), "server", "up", "--duration", "0.5"])
    assert result.exit_code == 0, result.output
    assert "Server ready on 127.0.0.1:" in result.output and "file/" not in result.output
    assert not any((tmp_path / "servers").iterdir())


def test_cli_server_exec_substitutes_port(tmp_path: Path) -> None:
    out = tmp_path / "port.txt"
    code = f"import sys; open(r'{out}', 'w').write(sys.argv[1])"
    result = CliRunner().invoke(
        main, ["-c", str(_fake_config_file(tmp_path)), "server", "exec", "--", sys.executable, "-c", code, "{port}"]
    )
    assert result.exit_code == 0, result.output
    assert out.read_text().isdigit()


def test_cli_eula_gate(tmp_path: Path) -> None:
    cfg = _fake_config_file(tmp_path)
    result = CliRunner().invoke(main, ["-c", str(cfg), "--set", "minecraft.accept_eula=false", "server", "up", "--duration", "0"])
    assert result.exit_code != 0 and "EULA" in result.output
