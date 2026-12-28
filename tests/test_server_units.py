from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest
from rcon_server import FakeRconServer

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import JarNotFound
from mirrorcraft.server import controls
from mirrorcraft.server.jar import MANIFEST_URL, fetch_server_jar, resolve_jar
from mirrorcraft.server.ports import free_ports
from mirrorcraft.server.properties import build_properties, parse_properties, render_properties
from mirrorcraft.server.rcon import RconAuthError, RconClient

# --------------------------------------------------------------------------- properties


def test_properties_roundtrip_and_escaping() -> None:
    props = {"level-type": "minecraft:normal", "motd": "a=b #c", "enable-rcon": True, "server-port": 25565}
    text = render_properties(props)
    assert "level-type=minecraft\\:normal" in text
    assert "enable-rcon=true" in text
    assert parse_properties(text) == {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in props.items()}


def test_build_properties_for_unattended_server() -> None:
    cfg = MirrorCraftConfig.model_validate(
        {"server": {"seed": "123", "extra_properties": {"view-distance": 4}}, "controls": {"difficulty": "easy"}}
    )
    props = build_properties(cfg, server_port=1, rcon_port=2, rcon_password="pw")
    assert props["enable-rcon"] is True and props["rcon.port"] == 2 and props["rcon.password"] == "pw"
    assert props["online-mode"] is False and props["spawn-protection"] == 0
    assert props["difficulty"] == "easy" and props["level-seed"] == "123"
    assert props["view-distance"] == 4  # extra_properties win
    assert props["enable-command-block"] is False


# --------------------------------------------------------------------------- controls


def test_world_and_player_control_commands() -> None:
    cfg = MirrorCraftConfig.model_validate(
        {"controls": {"effects": [{"id": "minecraft:haste", "amplifier": 1}], "xp_level": 100}}
    )
    world = controls.world_control_commands(cfg.controls)
    assert world[0] == "difficulty peaceful"
    assert "gamerule doDaylightCycle false" in world and "gamerule doWeatherCycle false" in world
    assert "gamerule doInsomnia false" in world
    assert world[-2:] == ["time set 6000", "weather clear"]
    assert controls.player_control_commands(cfg.controls, "MirrorBot") == [
        "effect give MirrorBot minecraft:haste 1000000 1 true",
        "xp set MirrorBot 100 levels",
    ]


@pytest.mark.parametrize("name", ["bad name", "x;stop", "a" * 17, ""])
def test_player_names_are_validated(name: str) -> None:
    with pytest.raises(ValueError):
        controls.advancement_test_command(name, "minecraft:story/mine_stone")


def test_server_output_parsers() -> None:
    assert controls.advancement_test_command("Bot", "minecraft:story/mine_stone") == (
        "execute if entity @a[name=Bot,advancements={minecraft:story/mine_stone=true}]"
    )
    assert controls.parse_test_result("Test passed, count: 1")
    assert not controls.parse_test_result("Test failed")
    text = "There are 3 data packs enabled: [vanilla (built-in)], [file/m01.zip (world)], [file/plains (world)]"
    assert controls.parse_datapack_list(text) == ["vanilla", "file/m01.zip", "file/plains"]
    assert controls.parse_player_list("There are 2 of a max of 4 players online: A, B_2") == ["A", "B_2"]
    assert controls.parse_player_list("There are 0 of a max of 4 players online: ") == []
    assert controls.is_command_error("Unknown or incomplete command, see below for error")
    assert not controls.is_command_error("Set the time to 6000")


# --------------------------------------------------------------------------- rcon


@pytest.fixture
def rcon_server():
    seen: list[str] = []

    def handler(cmd: str) -> str:
        seen.append(cmd)
        if cmd == "long":
            return "y" * 10_000
        if cmd == "exact":
            return "z" * 4096
        return f"echo {cmd}"

    srv = FakeRconServer("127.0.0.1", 0, "secret", handler).start()
    yield srv, seen
    srv.close()


def test_rcon_commands_and_multipacket_responses(rcon_server) -> None:
    srv, seen = rcon_server
    with RconClient("127.0.0.1", srv.port, "secret") as client:
        assert client.command("time set 6000") == "echo time set 6000"
        assert client.command("long") == "y" * 10_000
        assert client.command("exact") == "z" * 4096
        assert client.command("list") == "echo list"
        with pytest.raises(ValueError):
            client.command("a\nb")
        with pytest.raises(ValueError):
            client.command("say " + "x" * 2000)
    assert seen == ["time set 6000", "long", "exact", "list"]
    assert srv.dropped_connections == 0


def test_fake_rcon_is_as_strict_as_vanilla(rcon_server) -> None:
    """Regression: two packets in one read end the session on a vanilla server."""
    import socket
    import struct

    def packet(req_id: int, ptype: int, body: str) -> bytes:
        payload = body.encode()
        return struct.pack("<iii", len(payload) + 10, req_id, ptype) + payload + b"\x00\x00"

    srv, _ = rcon_server
    with socket.create_connection(("127.0.0.1", srv.port), timeout=5) as sock:
        sock.sendall(packet(1, 3, "secret"))
        assert struct.unpack("<ii", sock.recv(4096)[4:12])[0] == 1
        sock.sendall(packet(2, 2, "list") + packet(3, 0, ""))
        assert sock.recv(4096) == b""  # connection closed, nothing answered
    assert srv.dropped_connections == 1


def test_rcon_wrong_password(rcon_server) -> None:
    srv, _ = rcon_server
    with pytest.raises(RconAuthError):
        RconClient("127.0.0.1", srv.port, "wrong").connect()


def test_free_ports_are_distinct() -> None:
    ports = free_ports(4)
    assert len(set(ports)) == 4


# --------------------------------------------------------------------------- jar


def _fake_opener(jar_bytes: bytes, sha1: str):
    version_url = "https://example.invalid/1.19.json"
    jar_url = "https://example.invalid/server.jar"
    responses = {
        MANIFEST_URL: json.dumps({"versions": [{"id": "1.19", "url": version_url}]}).encode(),
        version_url: json.dumps({"downloads": {"server": {"url": jar_url, "sha1": sha1, "size": len(jar_bytes)}}}).encode(),
        jar_url: jar_bytes,
    }
    return lambda url: io.BytesIO(responses[url])


def test_fetch_verifies_sha1(tmp_path: Path) -> None:
    data = b"pretend this is a jar"
    path = fetch_server_jar("1.19", tmp_path, opener=_fake_opener(data, hashlib.sha1(data).hexdigest()))
    assert path == tmp_path / "servers" / "1.19" / "server.jar" and path.read_bytes() == data
    cfg = MirrorCraftConfig.model_validate({"minecraft": {"cache_dir": str(tmp_path)}})
    assert resolve_jar(cfg) == path


def test_fetch_rejects_bad_sha1_and_unknown_versions(tmp_path: Path) -> None:
    opener = _fake_opener(b"tampered", "0" * 40)
    with pytest.raises(JarNotFound, match="sha1 mismatch"):
        fetch_server_jar("1.19", tmp_path, opener=opener)
    assert not (tmp_path / "servers" / "1.19" / "server.jar").exists()
    with pytest.raises(JarNotFound, match="not in Mojang"):
        fetch_server_jar("9.99", tmp_path, opener=opener)


def test_resolve_jar_reports_how_to_fix(tmp_path: Path) -> None:
    cfg = MirrorCraftConfig.model_validate({"minecraft": {"cache_dir": str(tmp_path)}})
    with pytest.raises(JarNotFound, match="mirrorcraft server fetch"):
        resolve_jar(cfg)
    cfg = MirrorCraftConfig.model_validate({"minecraft": {"server_jar": str(tmp_path / "missing.jar")}})
    with pytest.raises(JarNotFound, match="missing file"):
        resolve_jar(cfg)
