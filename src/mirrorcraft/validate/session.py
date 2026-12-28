"""One validation world: a server (Vanilla, or Vanilla plus one Mirror pack), the shared body,
and the server-side setup that probes and routes need.

Everything the session does to the world goes through RCON and stays invisible to the body: it
resets the area around a fixed origin, gives probe items, places blocks and summons mobs next to
the player. Everything the body does is an ordinary skill call whose outcome the server decides.

The session also runs the load checks (game version, datapack enabled, every pack recipe known to
the server, task advancements present, no new errors in the startup log) and the isolation checks
(the body is not an operator, its RPC surface has no command or rule query, and nothing it returns
names the Mirror).
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.hashing import hash_obj
from mirrorcraft.env.body import Body
from mirrorcraft.env.client import EnvError
from mirrorcraft.env.types import ActionResult
from mirrorcraft.rules.view import PackFiles, full_id
from mirrorcraft.server.controls import is_command_error, player_control_commands
from mirrorcraft.server.instance import ServerInstance

PACK_FILE = "pack.zip"
"""Every Mirror is installed under the same neutral name (``file/pack.zip``)."""

RING = [(2, 0, 0), (2, 0, 1), (2, 0, -1), (0, 0, 2), (1, 0, 2), (-1, 0, 2), (0, 0, -2), (1, 0, -2), (-1, 0, -2),
        (3, 0, 0), (3, 0, 2), (3, 0, -2)]
"""Where resources go, relative to the origin (stations go on the other side)."""
STATION_SPOTS = {"crafting_table": (-2, 0, 0), "furnace": (-2, 0, 1), "blast_furnace": (-2, 0, -1),
                 "smoker": (-3, 0, 1), "enchanting_table": (-3, 0, -1)}
"""Half-width of the area reset around the origin."""
ENTITY_NBT = {"sheep": "{NoAI:1b,Color:0b}"}
"""Summoned mobs stand still (NoAI does not change drops); sheep are white to match their loot table."""

FORBIDDEN_RPC = ("chat", "command", "rcon", "datapacks", "recipes", "rules", "server")
"""Methods the body must not offer: any of them would let a policy read the rules."""

_LOG_LEVEL = re.compile(r"/(ERROR|WARN)\]:? ?(.*)$")
_LOG_NOISE = re.compile(r"\d+")


class Check(BaseModel):
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        return f"{'ok  ' if self.ok else 'FAIL'} {self.name}" + (f": {self.detail}" if self.detail else "")


class ProbeRun(BaseModel):
    probe: str
    status: str
    produced: dict[str, int] = Field(default_factory=dict)
    consumed: dict[str, int] = Field(default_factory=dict)
    message: str = ""
    problems: list[str] = Field(default_factory=list)
    """Disagreements with this world's prediction (after retries)."""
    attempts: int = 1

    @classmethod
    def of(cls, probe_id: str, result: ActionResult, problems: list[str], attempts: int) -> ProbeRun:
        return cls(probe=probe_id, status=result.status, produced=result.produced, consumed=result.consumed,
                   message=result.message, problems=problems, attempts=attempts)

    def as_result(self) -> ActionResult:
        return ActionResult(skill="", status=self.status, produced=self.produced, consumed=self.consumed, message=self.message)


def log_problems(lines: list[str]) -> list[str]:
    """ERROR and WARN lines of a startup log, with digits blanked so runs compare."""
    out = []
    for line in lines:
        m = _LOG_LEVEL.search(line)
        if m:
            out.append(f"{m.group(1)} {_LOG_NOISE.sub('#', m.group(2)).strip()}")
    return out


class WorldSession:
    """``with WorldSession(cfg, "M01", pack) as s: s.run_probe(...)``"""

    def __init__(self, cfg: MirrorCraftConfig, label: str, pack: Path | None = None) -> None:
        v = cfg.validation
        server = cfg.server
        if v.world is None:
            server = server.model_copy(update={"level_type": v.level_type, "generate_structures": False})
        self.cfg = cfg.model_copy(update={"server": server})
        self.label = label
        self.pack = Path(pack) if pack else None
        self.restore_ground = v.world is None
        self.server: ServerInstance | None = None
        self.body: Body | None = None
        self.player = cfg.env.username
        self.origin = (0, 0, 0)
        self.transcript: list[str] = []
        """Everything the body returned, serialized (scanned for leaks)."""
        self.started = 0.0
        self.settle = v.settle_seconds

    # ------------------------------------------------------------------ lifecycle

    def __enter__(self) -> WorldSession:
        self.started = time.monotonic()
        stamp = f"{_dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        packs = []
        if self.pack is not None:
            staged = Path(self.cfg.server.instances_dir) / f"stage-{stamp}" / PACK_FILE
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(self.pack.read_bytes())
            packs.append(staged)
        self.server = ServerInstance.create(self.cfg, world_template=self.cfg.validation.world, datapacks=packs,
                                            instance_id=f"validate-{stamp}")
        try:
            self.server.start()
        finally:
            for p in packs:
                p.unlink(missing_ok=True)
                p.parent.rmdir()
        try:
            self.server.apply_world_controls()
            self.body = Body(self.cfg).start()
            joined = self.body.connect(self.server.host, self.server.server_port)
            self._record(joined)
            self.server.wait_for_player(self.player)
            time.sleep(2 * self.settle)
            pos = self.observe()["position"]
            self.origin = (math.floor(pos["x"]), math.floor(pos["y"]), math.floor(pos["z"]))
            self.reset()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.body is not None:
            self.body.close()
            self.body = None
        if self.server is not None:
            try:
                self.server.stop()
            finally:
                self.server.cleanup()
            self.server = None

    @property
    def seconds(self) -> float:
        return round(time.monotonic() - self.started, 1)

    # ------------------------------------------------------------------ server side

    def cmd(self, command: str) -> str:
        assert self.server is not None
        return self.server.command(command)

    def _at(self, offset: tuple[int, int, int]) -> tuple[int, int, int]:
        ox, oy, oz = self.origin
        return (ox + offset[0], oy + offset[1], oz + offset[2])

    def reset(self) -> None:
        """Fresh area, empty inventory, no advancements or recipes, the episode's player controls."""
        x, y, z = self.origin
        p = self.player
        r = self.cfg.validation.reset_radius
        cmds = [f"tp {p} {x + 0.5} {y} {z + 0.5}", "kill @e[type=!player]",
                f"fill {x - r} {y} {z - r} {x + r} {y + 4} {z + r} air"]
        if self.restore_ground:
            cmds += [f"fill {x - r} {y - 3} {z - r} {x + r} {y - 2} {z + r} dirt",
                     f"fill {x - r} {y - 1} {z - r} {x + r} {y - 1} {z + r} grass_block"]
        cmds += [f"clear {p}", f"advancement revoke {p} everything", f"recipe take {p} *", f"effect clear {p}",
                 f"xp set {p} 0 levels", f"xp set {p} 0 points", "kill @e[type=item]"]
        cmds += player_control_commands(self.cfg.controls, p)
        for c in cmds:
            self.cmd(c)
        time.sleep(self.settle)

    def give(self, items: dict[str, int]) -> None:
        for item, n in items.items():
            reply = self.cmd(f"give {self.player} {full_id(item)} {int(n)}")
            if is_command_error(reply) or "Unknown item" in reply:
                raise ValueError(f"cannot give {item}: {reply}")

    def setblock(self, pos: tuple[int, int, int], block: str, keep: bool = True) -> bool:
        x, y, z = pos
        state = f"{full_id(block)}[persistent=true]" if block.endswith("_leaves") else full_id(block)
        reply = self.cmd(f"setblock {x} {y} {z} {state}" + (" keep" if keep else ""))
        return reply.startswith("Changed the block")

    def place_resource(self, block: str, offset: tuple[int, int, int]) -> bool:
        x, y, z = self._at(offset)
        if block == "sugar_cane":  # needs water beside the block it stands on
            dx = 1 if offset[0] >= 0 else -1
            if not self.setblock((x, y, z), block):
                return False
            self.setblock((x + dx, y - 1, z), "water", keep=False)
            return True
        return self.setblock((x, y, z), block)

    def place_station(self, station: str) -> None:
        if not self.setblock(self._at(STATION_SPOTS.get(station, (-2, 0, 2))), station, keep=False):
            raise RuntimeError(f"could not place {station}")
        time.sleep(self.settle)  # the block reaches the body's client on a later tick

    # ------------------------------------------------------------------ RouteWorld

    def home(self) -> None:
        x, y, z = self.origin
        self.cmd(f"tp {self.player} {x + 0.5} {y} {z + 0.5}")
        time.sleep(self.settle)

    def provide(self, kind: Literal["block", "entity"], name: str, n: int) -> int:
        placed = 0
        if kind == "block":
            for offset in RING:
                if placed >= n:
                    break
                if self.place_resource(name, offset):
                    placed += 1
        else:
            nbt = ENTITY_NBT.get(name, "{NoAI:1b}")
            for offset in RING[:n]:
                x, y, z = self._at(offset)
                if not is_command_error(self.cmd(f"summon {full_id(name)} {x + 0.5} {y} {z + 0.5} {nbt}")):
                    placed += 1
        time.sleep(self.settle)
        return placed

    def inventory(self) -> dict[str, int]:
        assert self.body is not None
        inv = self.body.inventory()
        self._record(inv)
        return inv

    def act(self, skill: str, args: dict[str, Any]) -> ActionResult:
        assert self.body is not None
        result = self.body.act(skill, args)
        self._record(result.model_dump())
        return result

    def observe(self) -> dict[str, Any]:
        assert self.body is not None
        obs = self.body.observe().model_dump()
        self._record(obs)
        return obs

    def _record(self, data: Any) -> None:
        self.transcript.append(json.dumps(data, sort_keys=True, default=str))

    # ------------------------------------------------------------------ checks

    def load_checks(self, pack: PackFiles | None, advancements: list[str], baseline: list[str] | None) -> tuple[list[Check], list[str]]:
        """Checks that the world is what it should be; returns (checks, new startup log problems)."""
        assert self.server is not None
        checks = []
        startup = self.server.startup_log()
        version = self.cfg.minecraft.version
        found = next((line for line in startup if "Starting minecraft server version" in line), "")
        checks.append(Check(name="game version", ok=found.rstrip().endswith(f"version {version}"),
                            detail=found.split("version")[-1].strip() if found else "no version line"))
        enabled = self.server.enabled_datapacks()
        files = [p for p in enabled if p.startswith("file/")]
        want = [f"file/{PACK_FILE}"] if self.pack is not None else []
        checks.append(Check(name="datapacks enabled", ok=files == want, detail=", ".join(enabled)))
        if pack is not None and pack.recipes:
            missing = []
            for rid in sorted(pack.recipes):
                reply = self.cmd(f"recipe give {self.player} {full_id(rid)}")
                if "Unknown recipe" in reply or is_command_error(reply):
                    missing.append(rid)
            self.cmd(f"recipe take {self.player} *")
            checks.append(Check(name="pack recipes loaded", ok=not missing,
                                detail=f"{len(pack.recipes) - len(missing)}/{len(pack.recipes)}" + (f"; unknown: {', '.join(missing[:6])}" if missing else "")))
        unknown = []
        for adv in advancements:
            reply = self.cmd(f"advancement revoke {self.player} only {adv}")
            if "Unknown advancement" in reply or "advancementNotFound" in reply or is_command_error(reply):
                unknown.append(adv)
        checks.append(Check(name="task advancements present", ok=not unknown,
                            detail=f"{len(advancements) - len(unknown)}/{len(advancements)}" + (f"; unknown: {', '.join(unknown)}" if unknown else "")))
        problems = log_problems(startup)
        new = [p for p in problems if baseline is None or p not in baseline]
        errors = [p for p in new if p.startswith("ERROR")]
        if baseline is not None:
            checks.append(Check(name="no new startup errors", ok=not errors, detail="; ".join(errors[:4])))
        return checks, new

    def isolation_checks(self, secrets: list[str]) -> list[Check]:
        """The body cannot ask the server for its rules, and nothing it returned names the Mirror."""
        assert self.server is not None and self.body is not None
        checks = []
        ops_file = self.server.instance_dir / "ops.json"
        ops = json.loads(ops_file.read_text(encoding="utf-8") or "[]") if ops_file.is_file() else []
        checks.append(Check(name="body is not an operator", ok=all(o.get("name") != self.player for o in ops)))
        offered = []
        for method in FORBIDDEN_RPC:
            try:
                self.body.client.call(method, {}, timeout=10)
                offered.append(method)
            except EnvError as exc:
                if exc.code != -32601:  # anything but "method not found" means it exists
                    offered.append(method)
        checks.append(Check(name="no rule or command access through the body", ok=not offered,
                            detail=f"offers {', '.join(offered)}" if offered else ", ".join(FORBIDDEN_RPC) + " absent"))
        text = "\n".join(self.transcript).lower()
        hits = sorted({s for s in secrets if s and s.lower() in text})
        checks.append(Check(name="body output does not name the Mirror", ok=not hits,
                            detail=f"found {', '.join(hits)}" if hits else f"{len(self.transcript)} replies scanned"))
        return checks

    def interface_hash(self) -> str:
        """Hash of what the body offers a policy (skills, options, observation fields)."""
        assert self.body is not None
        skills = self.body.client.call("skills")
        obs = self.observe()
        return hash_obj({"skills": skills, "options": self.body.options, "observation": sorted(obs)}, 16)
