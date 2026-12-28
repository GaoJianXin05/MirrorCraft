"""Real-server checks: the body reports what the server did, so a rule datapack changes outcomes.

Opt-in, because they need Java, the cached server jar and an accepted EULA:

    MIRRORCRAFT_SERVER_TESTS=1 MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true pytest tests/test_server_integration.py

Each test boots a superflat 1.19 server (about 20-40 s).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from mirrorcraft.core.config import load_config
from mirrorcraft.env.body import Body
from mirrorcraft.env.script import Expect, Script, Step, run_script
from mirrorcraft.server.instance import ServerInstance
from mirrorcraft.core.errors import JarNotFound
from mirrorcraft.server.jar import resolve_jar

REPO = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    os.environ.get("MIRRORCRAFT_SERVER_TESTS") != "1",
    reason="set MIRRORCRAFT_SERVER_TESTS=1 (and accept the EULA) to run real-server tests",
)


def _config(tmp_path: Path):  # type: ignore[no-untyped-def]
    cfg = load_config(
        [REPO / "presets" / "paper" / "config.yaml"],
        [
            "server.level_type=minecraft:flat",
            "server.generate_structures=false",
            f"server.instances_dir={tmp_path / 'servers'}",
        ],
    )
    if not cfg.minecraft.accept_eula:
        pytest.skip("the Minecraft EULA is not accepted (MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true)")
    try:
        resolve_jar(cfg)
    except JarNotFound:
        pytest.skip("server jar not cached: run `mirrorcraft server fetch`")
    if shutil.which(cfg.env.node) is None or not (REPO / "env" / "node_modules" / "mineflayer").is_dir():
        pytest.skip("node and env/node_modules are required")
    return cfg


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def make_rule_pack(root: Path) -> Path:
    """A hand-written Mirror pack touching each rule surface the body must report faithfully."""
    pack = root / "test_rules"
    _write(pack / "pack.mcmeta", {"pack": {"pack_format": 10, "description": "MirrorCraft integration test rules"}})
    data = pack / "data" / "minecraft"
    # recipe: one oak log now makes three birch planks
    _write(
        data / "recipes" / "oak_planks.json",
        {
            "type": "minecraft:crafting_shapeless",
            "ingredients": [{"item": "minecraft:oak_log"}],
            "result": {"item": "minecraft:birch_planks", "count": 3},
        },
    )
    # loot: iron ore drops two gold nuggets
    _write(
        data / "loot_tables" / "blocks" / "iron_ore.json",
        {
            "type": "minecraft:block",
            "pools": [
                {
                    "rolls": 1,
                    "entries": [
                        {
                            "type": "minecraft:item",
                            "name": "minecraft:gold_nugget",
                            "functions": [{"function": "minecraft:set_count", "count": 2}],
                        }
                    ],
                    "conditions": [{"condition": "minecraft:survives_explosion"}],
                }
            ],
        },
    )
    # smelting: raw iron smelts into copper
    _write(
        data / "recipes" / "iron_ingot_from_smelting_raw_iron.json",
        {
            "type": "minecraft:smelting",
            "ingredient": {"item": "minecraft:raw_iron"},
            "result": "minecraft:copper_ingot",
            "experience": 0.7,
            "cookingtime": 200,
        },
    )
    # tags: copper ore now needs a diamond pickaxe
    _write(data / "tags" / "blocks" / "needs_diamond_tool.json", {"replace": False, "values": ["minecraft:copper_ore"]})
    return pack


SETUP = [
    "clear {player}",
    "give {player} oak_log 2",
    "give {player} stone_pickaxe",
    "give {player} raw_iron 1",
    "give {player} coal 1",
    "give {player} furnace",
]


def paired_script(mirror: bool) -> Script:
    steps = [Step(rcon=c) for c in SETUP]
    steps += [
        Step(
            name="craft one oak log",
            act="craft_grid",
            args={"station": "inventory", "grid": [["oak_log"]]},
            expect=Expect(status="ok", produced={"birch_planks": 3} if mirror else {"oak_planks": 4}, consumed={"oak_log": 1}),
        ),
        Step(rcon="setblock {x+2} {y} {z} iron_ore"),
        Step(
            name="mine iron ore",
            act="mine",
            args={"block": "iron_ore"},
            expect=Expect(status="ok", produced={"gold_nugget": 2} if mirror else {"raw_iron": 1}),
        ),
        Step(rcon="setblock {x-2} {y} {z} copper_ore"),
        Step(
            name="mine copper ore with a stone pickaxe",
            act="mine",
            args={"block": "copper_ore"},
            expect=Expect(status="needs_tool", produced={}) if mirror else Expect(status="ok", produced_any=["raw_copper"]),
        ),
        Step(act="place", args={"block": "furnace"}, expect=Expect(status="ok")),
        Step(
            name="smelt raw iron",
            act="smelt",
            args={"input": "raw_iron"},
            expect=Expect(
                status="ok",
                produced={"copper_ingot": 1} if mirror else {"iron_ingot": 1},
                consumed={"raw_iron": 1, "coal": 1},
            ),
        ),
    ]
    return Script(description="paired rule check", steps=steps)


@pytest.mark.parametrize("mirror", [False, True], ids=["vanilla", "mirror"])
def test_body_reports_server_outcomes(tmp_path: Path, mirror: bool) -> None:
    cfg = _config(tmp_path)
    packs = [make_rule_pack(tmp_path)] if mirror else []
    name = cfg.env.username
    with ServerInstance.create(cfg, datapacks=packs) as srv:
        srv.apply_world_controls()
        if mirror:
            assert "file/test_rules.zip" in srv.enabled_datapacks()
        with Body(cfg) as body:
            joined = body.connect(srv.host, srv.server_port)
            assert joined["tags"] is True  # the server's tags reached the body
            srv.wait_for_player(name)
            srv.apply_player_controls(name)
            outcomes = run_script(paired_script(mirror), body, srv, name)
    failures = [o.line() for o in outcomes if not o.passed]
    assert not failures, "\n".join(failures)


# --------------------------------------------------------------------------- suite validation


def test_suite_validation_on_server(tmp_path: Path) -> None:
    """A paper Mirror passes on-server validation; the same pack with a recipe the server cannot
    parse fails the load check. Routes are off to keep this test to a few minutes."""
    from click.testing import CliRunner

    from mirrorcraft.cli import main
    from mirrorcraft.core.packing import read_zip, write_zip
    from mirrorcraft.design.suite import finalize_suite
    from mirrorcraft.rules.manifest import RuleManifest
    from mirrorcraft.validate.suite import validate_suite

    cfg = _config(tmp_path)
    out = tmp_path / "suites"
    args = ["-c", str(REPO / "presets" / "paper" / "config.yaml"), "--set", f"suite.output_dir={out}", "--set", "suite.id=v"]
    res = CliRunner().invoke(main, [*args, "suite", "add", str(REPO / "presets" / "paper" / "rules" / "M02.yaml")])
    assert res.exit_code == 0, res.output
    root = out / "v"

    bad = root / "mirrors" / "BAD"
    shutil.copytree(root / "mirrors" / "M02", bad)
    manifest = RuleManifest.load(bad / "manifest.json")
    manifest.id = "BAD"
    manifest.save(bad / "manifest.json")
    files = read_zip(bad / "pack.zip")
    files["data/minecraft/recipes/stick.json"] = json.dumps({
        "type": "minecraft:crafting_shaped", "pattern": ["#", "#"],
        "key": {"#": {"item": "minecraft:no_such_item"}}, "result": {"item": "minecraft:stick", "count": 4},
    })
    write_zip(files, bad / "pack.zip")
    finalize_suite(root)

    cfg = cfg.model_copy(update={"validation": cfg.validation.model_copy(update={"routes": False}),
                                 "suite": cfg.suite.model_copy(update={"output_dir": out, "id": "v"})})
    result = validate_suite(cfg, root, progress=print)
    good, broken = result.mirrors["M02"], result.mirrors["BAD"]
    assert good.verdict == "pass", "\n".join(good.lines())
    assert good.summary["probes_ok"] == good.summary["probes"]
    assert all(c.ok for c in good.isolation)
    assert broken.verdict == "fail"
    assert any("pack recipes loaded" in h and "stick" in h for h in broken.hard_failures), broken.hard_failures
    index = {row["id"]: row for row in json.loads((root / "index.json").read_text(encoding="utf-8"))}
    assert index["M02"]["validation"] == "pass" and index["BAD"]["validation"] == "fail"
    lock = json.loads((root / "suite.lock.json").read_text(encoding="utf-8"))
    assert "M02/validation" in lock["entries"]
