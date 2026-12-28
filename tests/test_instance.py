"""ServerInstance lifecycle against the fake server process (no Java, no jar)."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import fake_server_config, make_dir_datapack, make_zip_datapack
from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import EulaNotAccepted, InfraFault, ServerStartError
from mirrorcraft.server import controls
from mirrorcraft.server.instance import ServerCommandError, ServerInstance
from mirrorcraft.server.properties import parse_properties


def make_template(root: Path) -> Path:
    world = root / "template"
    (world / "region").mkdir(parents=True)
    (world / "playerdata").mkdir()
    (world / "advancements").mkdir()
    (world / "level.dat").write_bytes(b"level")
    (world / "session.lock").write_bytes(b"lock")
    (world / "region" / "r.0.0.mca").write_bytes(b"chunks")
    (world / "playerdata" / "bot.dat").write_bytes(b"inventory")
    return world


def test_eula_must_be_accepted(tmp_path: Path) -> None:
    cfg = fake_server_config(tmp_path).model_copy(deep=True)
    cfg.minecraft.accept_eula = False
    inst = ServerInstance.create(cfg, instance_id="x")
    with pytest.raises(EulaNotAccepted):
        inst.prepare()
    assert not inst.instance_dir.exists()


def test_prepare_copies_world_and_installs_datapacks(tmp_path: Path, fake_cfg: MirrorCraftConfig) -> None:
    template = make_template(tmp_path)
    zip_pack = make_zip_datapack(tmp_path / "m01.zip")
    dir_pack = make_dir_datapack(tmp_path / "plains")
    inst = ServerInstance.create(fake_cfg, world_template=template, datapacks=[zip_pack, dir_pack], instance_id="i1")
    inst.prepare()

    world = inst.world_dir
    assert (world / "level.dat").read_bytes() == b"level"
    assert (world / "region" / "r.0.0.mca").exists()
    assert not (world / "session.lock").exists()
    assert not (world / "playerdata").exists() and not (world / "advancements").exists()
    assert (template / "playerdata" / "bot.dat").exists()  # template untouched
    assert sorted(p.name for p in (world / "datapacks").iterdir()) == ["m01.zip", "plains.zip"]

    props = parse_properties((inst.instance_dir / "server.properties").read_text(encoding="utf-8"))
    assert props["rcon.port"] == str(inst.rcon_port) and props["server-port"] == str(inst.server_port)
    assert props["rcon.password"] == inst.rcon_password and props["level-type"] == "minecraft:normal"
    assert "eula=true" in (inst.instance_dir / "eula.txt").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        ServerInstance.create(fake_cfg, instance_id="i1").prepare()


def test_player_state_can_be_kept(tmp_path: Path) -> None:
    cfg = fake_server_config(tmp_path, reset_player_state=False)
    inst = ServerInstance.create(cfg, world_template=make_template(tmp_path), instance_id="keep")
    inst.prepare()
    assert (inst.world_dir / "playerdata" / "bot.dat").exists()


@pytest.mark.parametrize("bad", ["nometa.zip", "notapack.txt", "emptydir"])
def test_invalid_datapacks_are_rejected(tmp_path: Path, fake_cfg: MirrorCraftConfig, bad: str) -> None:
    path = tmp_path / bad
    if bad.endswith(".zip"):
        make_zip_datapack(path, with_meta=False)
    elif bad.endswith(".txt"):
        path.write_text("x", encoding="utf-8")
    else:
        path.mkdir()
    with pytest.raises(ValueError):
        ServerInstance.create(fake_cfg, datapacks=[path], instance_id=bad).prepare()


def test_full_lifecycle(tmp_path: Path, fake_cfg: MirrorCraftConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_PLAYERS", "MirrorBot")
    monkeypatch.setenv("FAKE_ADVANCEMENTS", "minecraft:story/mine_stone")
    cfg = fake_cfg.model_copy(deep=True)
    cfg.controls.xp_level = 100
    pack = make_zip_datapack(tmp_path / "m02.zip")
    inst = ServerInstance.create(cfg, datapacks=[pack], instance_id="life")
    with inst as srv:
        assert srv.running
        applied = srv.apply_world_controls()
        assert [c for c, _ in applied] == controls.world_control_commands(cfg.controls)
        assert srv.enabled_datapacks() == ["vanilla", "file/m02.zip"]
        srv.wait_for_player("MirrorBot", timeout_s=5)
        srv.apply_player_controls("MirrorBot")
        assert srv.has_advancement("MirrorBot", "minecraft:story/mine_stone") is True
        assert srv.has_advancement("MirrorBot", "minecraft:story/mine_diamond") is False
        with pytest.raises(ServerCommandError):
            srv.checked_command("bogus")
        with pytest.raises(InfraFault):
            srv.wait_for_player("Nobody", timeout_s=0.5)
        log = (srv.instance_dir / "commands.log").read_text(encoding="utf-8").splitlines()
        assert "xp set MirrorBot 100 levels" in log
        assert "Done" in srv.log_tail()
    assert not inst.running
    assert not inst.instance_dir.exists()  # cleaned up


def test_keep_instance(tmp_path: Path) -> None:
    cfg = fake_server_config(tmp_path, keep_instance=True)
    with ServerInstance.create(cfg, instance_id="kept") as srv:
        pass
    assert (srv.instance_dir / "server.log").is_file()
    assert "Stopping server" in (srv.instance_dir / "server.log").read_text(encoding="utf-8")


def test_crash_before_ready_is_an_infra_fault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_SERVER_MODE", "crash")
    inst = ServerInstance.create(fake_server_config(tmp_path), instance_id="crash")
    with pytest.raises(ServerStartError, match="exited with code 3"):
        inst.start()
    assert not inst.running
    inst.cleanup()


def test_startup_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_SERVER_MODE", "hang")
    cfg = fake_server_config(tmp_path).model_copy(deep=True)
    cfg.minecraft.startup_timeout_s = 2
    inst = ServerInstance.create(cfg, instance_id="hang")
    with pytest.raises(ServerStartError, match="not ready"):
        inst.start()
    assert not inst.running
    inst.cleanup()


def test_launch_command_template(tmp_path: Path) -> None:
    cfg = MirrorCraftConfig.model_validate(
        {
            "minecraft": {"server_jar": None, "launch": ["{java}", "-Xmx{memory}", "-Dx={notaplaceholder}"], "memory": "1G"},
            "server": {"instances_dir": str(tmp_path)},
        }
    )
    assert ServerInstance.create(cfg).launch_command() == ["java", "-Xmx1G", "-Dx={notaplaceholder}"]


def test_default_launch_uses_shared_bundler_repo(tmp_path: Path) -> None:
    jar = tmp_path / "cache" / "servers" / "1.19" / "server.jar"
    jar.parent.mkdir(parents=True)
    jar.write_bytes(b"jar")
    cfg = MirrorCraftConfig.model_validate(
        {"minecraft": {"cache_dir": str(tmp_path / "cache"), "jvm_args": []}, "server": {"instances_dir": str(tmp_path)}}
    )
    cmd = ServerInstance.create(cfg).launch_command()
    repo = tmp_path / "cache" / "bundler" / "1.19"
    assert cmd == ["java", "-Xmx2G", f"-DbundlerRepoDir={repo}", "-jar", str(jar), "nogui"]
    assert repo.is_dir()
