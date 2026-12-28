"""Server commands for world/player controls and server-side checks.

These are pure functions returning command strings, so they can be tested
without a server and reused by the runner and the validators.
"""

from __future__ import annotations

import re

from mirrorcraft.core.config import ControlsConfig

PLAYER_NAME = re.compile(r"^[A-Za-z0-9_]{1,16}$")
RESOURCE_ID = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")
GAMERULE = re.compile(r"^[A-Za-z]+$")


def _player(name: str) -> str:
    if not PLAYER_NAME.match(name):
        raise ValueError(f"invalid player name {name!r}")
    return name


def _resource(rid: str) -> str:
    if not RESOURCE_ID.match(rid):
        raise ValueError(f"invalid resource id {rid!r}")
    return rid


def _rule_value(value: bool | int) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(int(value))


def world_control_commands(c: ControlsConfig) -> list[str]:
    cmds = [f"difficulty {c.difficulty}"]
    rules: dict[str, bool | int] = {}
    if c.freeze_time:
        rules["doDaylightCycle"] = False
    if c.freeze_weather:
        rules["doWeatherCycle"] = False
    rules.update(c.gamerules)
    for name, value in rules.items():
        if not GAMERULE.match(name):
            raise ValueError(f"invalid gamerule {name!r}")
        cmds.append(f"gamerule {name} {_rule_value(value)}")
    if c.time is not None:
        cmds.append(f"time set {int(c.time)}")
    if c.weather is not None:
        cmds.append(f"weather {c.weather}")
    return cmds


def player_control_commands(c: ControlsConfig, player: str) -> list[str]:
    p = _player(player)
    cmds = [
        f"effect give {p} {_resource(e.id)} {e.seconds} {e.amplifier} true" for e in c.effects
    ]
    if c.xp_level:
        cmds.append(f"xp set {p} {int(c.xp_level)} levels")
    return cmds


def advancement_test_command(player: str, advancement: str) -> str:
    """A server-side check that never involves the agent's client."""
    return f"execute if entity @a[name={_player(player)},advancements={{{_resource(advancement)}=true}}]"


def parse_test_result(text: str) -> bool:
    return text.strip().startswith("Test passed")


_PACK = re.compile(r"\[([^\]]+?) \((?:built-in|world|feature)\)\]")


def parse_datapack_list(text: str) -> list[str]:
    """Pack names from ``datapack list enabled`` output, e.g. ``file/m01.zip``."""
    return _PACK.findall(text)


def parse_player_list(text: str) -> list[str]:
    """Player names from ``list`` output: ``There are 1 of a max of 4 players online: Bot``."""
    _, _, names = text.partition(":")
    return [n.strip() for n in names.split(",") if n.strip()]


_COMMAND_ERRORS = ("Unknown or incomplete command", "Incorrect argument for command", "<--[HERE]")


def is_command_error(response: str) -> bool:
    return any(marker in response for marker in _COMMAND_ERRORS)
