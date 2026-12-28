"""One managed, headless Minecraft server for one episode.

Lifecycle::

    with ServerInstance.create(cfg, world_template=..., datapacks=[...]) as srv:
        srv.apply_world_controls()
        ...  # agent joins on srv.host:srv.server_port
        srv.apply_player_controls("MirrorBot")
        srv.has_advancement("MirrorBot", "minecraft:story/mine_stone")

Every instance works on its own copy of the world template, so each episode
starts from a fresh world (inventory, advancements, entities, drops and block
state reset), and installs its datapacks before the first start so that
world-generation packs apply at world creation.
"""

from __future__ import annotations

import collections
import datetime as _dt
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import EulaNotAccepted, InfraFault, ServerStartError
from mirrorcraft.core.packing import zip_directory
from mirrorcraft.server import controls
from mirrorcraft.server.jar import bundler_repo_dir, resolve_jar
from mirrorcraft.server.ports import free_ports
from mirrorcraft.server.properties import build_properties, render_properties
from mirrorcraft.server.rcon import RconClient, RconError

READY = re.compile(r"Done \([0-9.,]+s\)! For help")
FATAL_MARKERS = ("FAILED TO BIND TO PORT", "You need to agree to the EULA")
PLAYER_STATE_DIRS = ("playerdata", "advancements", "stats")


class ServerCommandError(InfraFault):
    """The server rejected a command issued by the framework itself."""


def install_datapack(src: Path, datapacks_dir: Path) -> Path:
    """Install a datapack (directory or .zip) into ``datapacks_dir`` after a basic sanity check.

    Directories are installed as a deterministic zip: the server loads both the same way, and a
    single file avoids deep paths (Windows' 260-character limit) inside instance directories.
    """
    src = Path(src)
    datapacks_dir.mkdir(parents=True, exist_ok=True)
    name = src.name if src.suffix.lower() == ".zip" else f"{src.name}.zip"
    dst = datapacks_dir / name
    if dst.exists():
        raise ValueError(f"datapack {name!r} is installed twice")
    if src.is_dir():
        if not (src / "pack.mcmeta").is_file():
            raise ValueError(f"{src} is not a datapack (no pack.mcmeta)")
        zip_directory(src, dst)
    elif src.is_file() and src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src) as zf:
            if "pack.mcmeta" not in zf.namelist():
                raise ValueError(f"{src} is not a datapack (no pack.mcmeta at the archive root)")
        shutil.copy2(src, dst)
    else:
        raise ValueError(f"datapack must be a directory or a .zip file: {src}")
    return dst


def _substitute(part: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        part = part.replace("{" + key + "}", value)
    return part


def _rmtree_retry(path: Path, attempts: int = 10, delay_s: float = 0.5) -> None:
    # Windows may keep file handles open for a moment after the JVM exits.
    for i in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(delay_s)


class ServerInstance:
    def __init__(
        self,
        cfg: MirrorCraftConfig,
        instance_dir: Path,
        *,
        world_template: Path | None = None,
        datapacks: Sequence[Path] = (),
        level_name: str = "world",
    ) -> None:
        self.cfg = cfg
        self.instance_dir = Path(instance_dir)
        self.world_template = Path(world_template) if world_template else None
        self.datapacks = [Path(p) for p in datapacks]
        self.level_name = level_name
        self.rcon_password = cfg.server.rcon_password or secrets.token_urlsafe(18)
        self.server_port = 0
        self.rcon_port = 0
        self.process: subprocess.Popen[str] | None = None
        self._rcon: RconClient | None = None
        self._lines: collections.deque[str] = collections.deque(maxlen=500)
        self._startup: list[str] = []
        self._ready = threading.Event()
        self._fatal: str | None = None
        self._reader: threading.Thread | None = None
        self._log_fh = None
        self._prepared = False

    @classmethod
    def create(
        cls,
        cfg: MirrorCraftConfig,
        *,
        world_template: Path | None = None,
        datapacks: Sequence[Path] = (),
        instance_id: str | None = None,
        level_name: str = "world",
    ) -> ServerInstance:
        instance_id = instance_id or f"{_dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
        return cls(
            cfg,
            Path(cfg.server.instances_dir) / instance_id,
            world_template=world_template,
            datapacks=datapacks,
            level_name=level_name,
        )

    # ------------------------------------------------------------------ properties

    @property
    def host(self) -> str:
        return self.cfg.server.host

    @property
    def world_dir(self) -> Path:
        return self.instance_dir / self.level_name

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def log_tail(self, n: int = 40) -> str:
        return "\n".join(list(self._lines)[-n:])

    def startup_log(self) -> list[str]:
        """Every server line up to "Done": where datapack load errors are reported."""
        return list(self._startup)

    def launch_command(self) -> list[str]:
        mc = self.cfg.minecraft
        template = mc.launch or [
            "{java}",
            "-Xmx{memory}",
            "-DbundlerRepoDir={bundler_repo}",
            *mc.jvm_args,
            "-jar",
            "{jar}",
            "nogui",
        ]
        values = {"java": mc.java, "memory": mc.memory, "python": sys.executable}
        if any("{jar}" in part for part in template):
            values["jar"] = str(resolve_jar(self.cfg))
        if any("{bundler_repo}" in part for part in template):
            repo = bundler_repo_dir(mc.version, mc.cache_dir)
            repo.mkdir(parents=True, exist_ok=True)
            values["bundler_repo"] = str(repo)
        return [_substitute(part, values) for part in template]

    # ------------------------------------------------------------------ lifecycle

    def prepare(self) -> None:
        """Create the instance directory: world copy, datapacks, properties, EULA."""
        if self._prepared:
            return
        if not self.cfg.minecraft.accept_eula:
            raise EulaNotAccepted()
        if self.instance_dir.exists() and any(self.instance_dir.iterdir()):
            raise FileExistsError(f"instance directory is not empty: {self.instance_dir}")
        self.instance_dir.mkdir(parents=True, exist_ok=True)

        if self.world_template is not None:
            if not self.world_template.is_dir():
                raise FileNotFoundError(f"world template not found: {self.world_template}")
            shutil.copytree(self.world_template, self.world_dir, ignore=shutil.ignore_patterns("session.lock"))
            if self.cfg.server.reset_player_state:
                for name in PLAYER_STATE_DIRS:
                    shutil.rmtree(self.world_dir / name, ignore_errors=True)
        datapacks_dir = self.world_dir / "datapacks"
        datapacks_dir.mkdir(parents=True, exist_ok=True)
        for pack in self.datapacks:
            install_datapack(pack, datapacks_dir)

        self.server_port, self.rcon_port = free_ports(2, self.host)
        props = build_properties(
            self.cfg,
            server_port=self.server_port,
            rcon_port=self.rcon_port,
            rcon_password=self.rcon_password,
            level_name=self.level_name,
        )
        (self.instance_dir / "server.properties").write_text(render_properties(props), encoding="utf-8")
        (self.instance_dir / "eula.txt").write_text(
            "# Accepted by the user through minecraft.accept_eula (https://aka.ms/MinecraftEULA)\neula=true\n",
            encoding="utf-8",
        )
        self._prepared = True

    def start(self) -> ServerInstance:
        self.prepare()
        cmd = self.launch_command()
        self._log_fh = (self.instance_dir / "server.log").open("w", encoding="utf-8")
        extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=self.instance_dir,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **extra,
            )
        except OSError as exc:
            self._close_log()
            raise ServerStartError(f"could not launch {cmd[0]!r}: {exc}") from exc
        self._reader = threading.Thread(target=self._read_output, name="mc-server-output", daemon=True)
        self._reader.start()

        timeout = self.cfg.minecraft.startup_timeout_s
        deadline = time.monotonic() + timeout
        try:
            while not self._ready.is_set():
                if self._fatal:
                    if "EULA" in self._fatal:
                        raise EulaNotAccepted()
                    raise ServerStartError(f"server failed: {self._fatal}\n{self.log_tail()}")
                if self.process.poll() is not None:
                    raise ServerStartError(
                        f"server exited with code {self.process.returncode} before it was ready\n{self.log_tail()}"
                    )
                if time.monotonic() > deadline:
                    raise ServerStartError(f"server not ready after {timeout:.0f}s\n{self.log_tail()}")
                self._ready.wait(0.2)
            remaining = max(5.0, deadline - time.monotonic())
            self._rcon = RconClient(self.host, self.rcon_port, self.rcon_password).connect_with_retry(remaining)
        except BaseException:
            self._kill()
            raise
        return self

    def stop(self) -> None:
        proc = self.process
        if proc is None:
            return
        if proc.poll() is None:
            try:
                if self._rcon is not None:
                    self._rcon.command("stop")
            except (RconError, OSError):
                pass
            try:
                proc.wait(timeout=self.cfg.minecraft.stop_timeout_s)
            except subprocess.TimeoutExpired:
                self._write_stdin("stop")
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
        self._finish()

    def cleanup(self) -> None:
        if self.running:
            raise RuntimeError("stop the server before cleaning up its instance directory")
        if not self.cfg.server.keep_instance:
            _rmtree_retry(self.instance_dir)

    def __enter__(self) -> ServerInstance:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            self.stop()
        finally:
            self.cleanup()

    # ------------------------------------------------------------------ commands

    def command(self, cmd: str) -> str:
        if self._rcon is None:
            raise RconError("server is not running")
        return self._rcon.command(cmd)

    def checked_command(self, cmd: str) -> str:
        response = self.command(cmd)
        if controls.is_command_error(response):
            raise ServerCommandError(f"server rejected {cmd!r}: {response}")
        return response

    def apply_world_controls(self) -> list[tuple[str, str]]:
        return [(c, self.checked_command(c)) for c in controls.world_control_commands(self.cfg.controls)]

    def apply_player_controls(self, player: str) -> list[tuple[str, str]]:
        return [(c, self.checked_command(c)) for c in controls.player_control_commands(self.cfg.controls, player)]

    def has_advancement(self, player: str, advancement: str) -> bool:
        return controls.parse_test_result(self.command(controls.advancement_test_command(player, advancement)))

    def enabled_datapacks(self) -> list[str]:
        return controls.parse_datapack_list(self.command("datapack list enabled"))

    def online_players(self) -> list[str]:
        return controls.parse_player_list(self.command("list"))

    def wait_for_player(self, player: str, timeout_s: float = 30.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if player in self.online_players():
                return
            time.sleep(0.25)
        raise InfraFault(f"player {player!r} did not join within {timeout_s:.0f}s")

    # ------------------------------------------------------------------ internals

    def _read_output(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        for raw in self.process.stdout:
            line = raw.rstrip("\r\n")
            self._lines.append(line)
            if not self._ready.is_set():
                self._startup.append(line)
            if self._log_fh is not None:
                self._log_fh.write(line + "\n")
                self._log_fh.flush()
            if READY.search(line):
                self._ready.set()
            elif any(marker in line for marker in FATAL_MARKERS):
                self._fatal = line

    def _write_stdin(self, text: str) -> None:
        try:
            if self.process is not None and self.process.stdin is not None:
                self.process.stdin.write(text + "\n")
                self.process.stdin.flush()
        except OSError:
            pass

    def _kill(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        self._finish()

    def _finish(self) -> None:
        if self._rcon is not None:
            self._rcon.close()
            self._rcon = None
        if self._reader is not None:
            self._reader.join(timeout=5)
            self._reader = None
        if self.process is not None:
            for stream in (self.process.stdin, self.process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass
        self.process = None
        self._close_log()

    def _close_log(self) -> None:
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None

    def __repr__(self) -> str:
        state = "running" if self.running else "stopped"
        return f"ServerInstance({self.instance_dir}, {state}, port={self.server_port}, rcon={self.rcon_port})"
