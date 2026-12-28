"""Skill spec, result types, scripts and the Body wrapper (no Minecraft server needed)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import ConfigError
from mirrorcraft.env.body import Body
from mirrorcraft.env.client import EnvError
from mirrorcraft.env.script import Expect, Script, Step, fill_placeholders
from mirrorcraft.env.skills import SkillSpec, default_spec, parse_command
from mirrorcraft.env.types import ActionResult, Observation

REPO = Path(__file__).resolve().parents[1]
NODE_READY = shutil.which("node") is not None and (REPO / "env" / "node_modules" / "mineflayer").is_dir()


def test_spec_loads_all_skills() -> None:
    spec = default_spec()
    assert spec.version == 1
    assert spec.names == [
        "mine", "explore", "prepare_access", "craft_grid", "smelt", "attack", "enchant",
        "place", "equip", "collect", "ascend", "trade", "wait",
    ]
    assert "ok" in spec.statuses and "needs_tool" in spec.statuses
    mine = spec.get("mine")
    assert mine.signature() == "mine(block: id, count: int 1..4 = 1)"
    assert spec.get("smelt").arg("station").values == ("furnace", "blast_furnace", "smoker")
    with pytest.raises(KeyError, match="unknown skill"):
        spec.get("fly")


def test_spec_subset_and_description() -> None:
    spec = default_spec().subset(["wait", "mine"])
    assert spec.names == ["wait", "mine"]
    text = spec.describe()
    assert text.splitlines()[0].startswith("- wait(ticks: int 1..200 = 20)")
    assert default_spec().subset(None) is default_spec()


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("mine block=oak_log count=2", ("mine", {"block": "oak_log", "count": 2})),
        ("wait", ("wait", {})),
        ("craft_grid station=inventory grid='[[\"oak_log\"]]'", ("craft_grid", {"station": "inventory", "grid": [["oak_log"]]})),
        ('{"skill": "equip", "args": {"item": "stick"}}', ("equip", {"item": "stick"})),
    ],
)
def test_parse_command(line: str, expected: tuple[str, dict]) -> None:
    assert parse_command(line) == expected


@pytest.mark.parametrize("line", ["", "mine oak_log", '{"args": {}}'])
def test_parse_command_rejects(line: str) -> None:
    with pytest.raises(ValueError):
        parse_command(line)


def test_action_result_summary() -> None:
    r = ActionResult(
        skill="craft_grid",
        args={"station": "inventory", "grid": [["oak_log"]]},
        status="ok",
        message="crafted 4 oak_planks",
        produced={"oak_planks": 4},
        consumed={"oak_log": 1},
    )
    assert r.ok and r.changed
    assert r.summary() == (
        'craft_grid(station="inventory", grid=[["oak_log"]]) -> ok | crafted 4 oak_planks | +4 oak_planks, -1 oak_log'
    )
    empty = ActionResult(skill="wait", status="ok")
    assert empty.summary().endswith("inventory unchanged") and not empty.changed


def test_observation_accepts_extra_fields() -> None:
    obs = Observation.model_validate(
        {"position": {"x": 1, "y": 2, "z": 3}, "experience": {"level": 7, "points": 0}, "future_field": 1}
    )
    assert obs.level == 7 and obs.model_extra == {"future_field": 1}


def test_expect_check() -> None:
    r = ActionResult(skill="mine", status="ok", produced={"raw_iron": 1})
    assert Expect(status="ok", produced={"raw_iron": 1}).check(r) == []
    assert Expect(status=["ok", "no_target"], produced_any=["raw_iron", "iron_ore"]).check(r) == []
    problems = Expect(status="no_target", consumed={"stone": 1}, produced_none=["raw_iron"]).check(r)
    assert len(problems) == 3


def test_step_validation() -> None:
    with pytest.raises(ValueError):
        Step(rcon="say hi", act="wait")
    with pytest.raises(ValueError):
        Step(rcon="say hi", expect=Expect(status="ok"))
    with pytest.raises(ValueError):
        Step()
    assert Step(observe=True).observe


def test_script_load(tmp_path: Path) -> None:
    good = tmp_path / "s.yaml"
    good.write_text("steps:\n  - act: wait\n    args: {ticks: 5}\n    expect: {status: ok}\n", encoding="utf-8")
    assert Script.load(good).steps[0].args == {"ticks": 5}
    bad = tmp_path / "bad.yaml"
    bad.write_text("steps:\n  - act: wait\n    expect: {colour: red}\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        Script.load(bad)


def test_example_scripts_are_valid() -> None:
    spec = default_spec()
    for path in (REPO / "examples" / "scripts").glob("*.yaml"):
        for step in Script.load(path).steps:
            if step.act is not None:
                spec.get(step.act)


def test_fill_placeholders() -> None:
    assert fill_placeholders("setblock {x+2} {y} {z-1} stone", "Bot", (10, -60, 3)) == "setblock 12 -60 2 stone"
    assert fill_placeholders("give {player} dirt", "Bot", None) == "give Bot dirt"
    with pytest.raises(ValueError):
        fill_placeholders("setblock {x} 0 0 stone", "Bot", None)


def test_spec_json_round_trip() -> None:
    spec = default_spec()
    again = SkillSpec.load(spec.path)
    assert again == spec


@pytest.mark.skipif(not NODE_READY, reason="node and env/node_modules are required")
def test_body_handshake_without_server(tmp_path: Path) -> None:
    cfg = MirrorCraftConfig()
    with Body(cfg) as body:
        assert body.spec.names == default_spec().names
        with pytest.raises(EnvError, match="not connected"):
            body.act("wait")
        options = body.client.call("options")
        assert options["search_radius"] == 32 and options["scaffold_blocks"] == ["dirt"]
        with pytest.raises(EnvError, match="unknown body option"):
            body.client.call("connect", {"port": 1, "options": {"nope": 1}})
