"""Stand-in for a Minecraft server process, used by the tests instead of a real jar.

It behaves like the parts of a vanilla server that ServerInstance relies on:
reads server.properties from its working directory, refuses to run without an
accepted eula.txt, prints the vanilla "Done" line, serves RCON (started a moment
after "Done", like the real server), records every command to commands.log and
exits on ``stop``.

Environment knobs: FAKE_SERVER_MODE=ok|crash|hang, FAKE_PLAYERS="a,b",
FAKE_ADVANCEMENTS="minecraft:story/mine_stone,...".
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rcon_server import FakeRconServer  # noqa: E402

from mirrorcraft.server.properties import parse_properties  # noqa: E402


def log(msg: str) -> None:
    print(f"[00:00:00] [Server thread/INFO]: {msg}", flush=True)


def main() -> int:
    cwd = Path.cwd()
    eula = cwd / "eula.txt"
    if not eula.is_file() or "eula=true" not in eula.read_text(encoding="utf-8"):
        log("You need to agree to the EULA in order to run the server. Go to eula.txt for more info.")
        return 0
    mode = os.environ.get("FAKE_SERVER_MODE", "ok")
    if mode == "crash":
        log("Something went terribly wrong")
        return 3

    props = parse_properties((cwd / "server.properties").read_text(encoding="utf-8"))
    world = cwd / props["level-name"]
    (world / "datapacks").mkdir(parents=True, exist_ok=True)
    players = [p for p in os.environ.get("FAKE_PLAYERS", "").split(",") if p]
    advancements = set(filter(None, os.environ.get("FAKE_ADVANCEMENTS", "").split(",")))
    stop = threading.Event()
    commands = (cwd / "commands.log").open("a", encoding="utf-8")

    def handle(cmd: str) -> str:
        commands.write(cmd + "\n")
        commands.flush()
        if cmd == "stop":
            threading.Timer(0.05, stop.set).start()
            return "Stopping the server"
        if cmd == "list":
            return f"There are {len(players)} of a max of {props['max-players']} players online: {', '.join(players)}"
        if cmd == "datapack list enabled":
            packs = ["[vanilla (built-in)]"] + [f"[file/{p.name} (world)]" for p in sorted((world / "datapacks").iterdir())]
            return f"There are {len(packs)} data packs enabled: {', '.join(packs)}"
        m = re.fullmatch(r"execute if entity @a\[name=(\w+),advancements=\{([^=]+)=true\}\]", cmd)
        if m:
            return "Test passed, count: 1" if m.group(1) in players and m.group(2) in advancements else "Test failed"
        if cmd == "long":
            return "x" * 10_000
        if cmd.split()[0] in {"difficulty", "gamerule", "time", "weather", "effect", "xp"}:
            return f"ok: {cmd}"
        return f"Unknown or incomplete command, see below for error\n{cmd}<--[HERE]"

    log(f"Starting minecraft server on {props['server-ip']}:{props['server-port']}")
    if mode == "hang":
        time.sleep(3600)
        return 0
    log('Done (0.123s)! For help, type "help"')
    time.sleep(0.3)
    rcon = FakeRconServer(props["server-ip"], int(props["rcon.port"]), props["rcon.password"], handle).start()
    log(f"RCON running on {props['server-ip']}:{rcon.port}")

    def watch_stdin() -> None:
        for line in sys.stdin:
            if line.strip() == "stop":
                stop.set()
                return

    threading.Thread(target=watch_stdin, daemon=True).start()
    stop.wait()
    rcon.close()
    commands.close()
    log("Stopping server")
    return 0


if __name__ == "__main__":
    sys.exit(main())
