"""Operators, analyzer, designers and suites against the real extracted 1.19 data.

Skipped unless ``mirrorcraft rules vanilla`` has been run for the paper preset's version.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from conftest import REPO
from mirrorcraft.cli import main
from mirrorcraft.core.config import MirrorCraftConfig, load_config
from mirrorcraft.rules.vanilla import MARKER, vanilla_dir

PRESET = REPO / "presets" / "paper" / "config.yaml"
PAPER_RULES = sorted((REPO / "presets" / "paper" / "rules").glob("M*.yaml"))
TASKS = ["iron_armor", "diamond", "enchantment"]


def _paper_cfg(*overrides: str) -> MirrorCraftConfig:
    return load_config([PRESET], list(overrides), environ={})


_base = _paper_cfg()
if not (vanilla_dir(_base.minecraft.version, _base.minecraft.cache_dir) / MARKER).is_file():
    pytest.skip("vanilla data not extracted (run `mirrorcraft rules vanilla`)", allow_module_level=True)

import mirrorcraft.design  # noqa: E402,F401  (registers designers)
from mirrorcraft.design.context import DesignContext  # noqa: E402
from mirrorcraft.design.llm import LLMDesigner, PromptBuilder  # noqa: E402
from mirrorcraft.design.suite import build_suite  # noqa: E402
from mirrorcraft.llm import Scripted  # noqa: E402
from mirrorcraft.rules.manifest import RuleManifest, compile_manifest  # noqa: E402
from mirrorcraft.rules.operators import OPERATORS, get_operator  # noqa: E402


@pytest.fixture(scope="module")
def ctx() -> DesignContext:
    return DesignContext(_base)


def _manifest(*changes: dict, mid: str = "t") -> RuleManifest:
    return RuleManifest(id=mid, selected_tasks=TASKS, changes=list(changes))


def _pack_json(ev, path: str) -> dict:  # type: ignore[no-untyped-def]
    return json.loads(ev.compiled.files[path])


# --------------------------------------------------------------------------- operators and compiler


@pytest.mark.parametrize("name", OPERATORS.names())
def test_operator_example_compiles(ctx: DesignContext, name: str) -> None:
    compiled = compile_manifest(_manifest(get_operator(name).example), ctx.vanilla)
    assert "pack.mcmeta" in compiled.files
    assert json.loads(compiled.files["pack.mcmeta"])["pack"]["pack_format"] == ctx.vanilla.pack_format
    assert compiled.touched and all(not p.startswith("data/minecraft/advancements") for p in compiled.files)


def test_compile_is_deterministic(ctx: DesignContext, tmp_path: Path) -> None:
    m = RuleManifest.load(PAPER_RULES[0])
    a = compile_manifest(m, ctx.vanilla).write_zip(tmp_path / "a.zip")
    b = compile_manifest(m, ctx.vanilla).write_zip(tmp_path / "b.zip")
    assert a.read_bytes() == b.read_bytes()


def test_multi_target_placeholders(ctx: DesignContext) -> None:
    ev = ctx.evaluate(_manifest({"op": "loot_replace", "target": ["blocks/oak_log", "blocks/birch_log"],
                                 "params": {"item": "{prefix}_planks", "count": 2}}))
    assert ev.compiled is not None, ev.compile_errors
    for wood in ("oak", "birch"):
        text = json.dumps(_pack_json(ev, f"data/minecraft/loot_tables/blocks/{wood}_log.json"))
        assert f"minecraft:{wood}_planks" in text
    groups = ev.compiled.rule_groups()
    assert len(groups) == 1 and {"mine:oak_log", "mine:birch_log"} <= set(groups[0].actions)


def test_process_output_rewires_furnace_recipes(ctx: DesignContext) -> None:
    ev = ctx.evaluate(_manifest(get_operator("process_output").example))
    assert ev.compiled is not None, ev.compile_errors
    added = [p for p in ev.compiled.files if p.startswith("data/mirrorcraft/recipes/")]
    assert added and all("iron_pickaxe_from" in p for p in added)
    nugget = json.dumps(_pack_json(ev, "data/minecraft/recipes/iron_nugget_from_smelting.json"))
    assert "minecraft:iron_hoe" not in nugget


def test_invalid_changes_are_reported(ctx: DesignContext) -> None:
    for change in (
        {"op": "recipe_output", "target": "no_such_recipe", "params": {"count": 2}},
        {"op": "loot_count", "target": "blocks/iron_ore", "params": {"count": -1}},
        {"op": "no_such_op", "target": "stick"},
        {"op": "loot_replace", "target": "blocks/iron_ore", "params": {"item": "no_such_item"}},
    ):
        ev = ctx.evaluate(_manifest(change))
        assert not ev.ok and ev.compile_errors, change


# --------------------------------------------------------------------------- analyzer


@pytest.mark.parametrize("path", PAPER_RULES, ids=lambda p: p.stem)
def test_paper_suites_pass_static_checks(ctx: DesignContext, path: Path) -> None:
    ev = ctx.evaluate(RuleManifest.load(path))
    assert ev.ok, ev.compile_errors or ev.report.hard_failures
    assert len(ev.report.rules) == len(ev.manifest.changes)
    assert all(r.encounterable and (r.observable or r.enabling) and r.relevant_tasks for r in ev.report.rules)


def test_unsolvable_task_is_a_hard_failure(ctx: DesignContext) -> None:
    ev = ctx.evaluate(_manifest({"op": "loot_replace", "target": ["blocks/diamond_ore", "blocks/deepslate_diamond_ore"],
                                 "params": {"item": "cobblestone"}}))
    assert ev.compiled is not None and not ev.ok
    assert any("diamond" in h for h in ev.report.hard_failures)


def test_off_route_rule_is_a_hard_failure(ctx: DesignContext) -> None:
    ev = ctx.evaluate(_manifest({"op": "recipe_output", "target": "cake", "params": {"count": 2}}))
    assert ev.compiled is not None and not ev.ok
    assert any("route" in h for h in ev.report.hard_failures)


def test_shortcut_is_a_warning_not_a_failure(ctx: DesignContext) -> None:
    ev = ctx.evaluate(RuleManifest.load(next(p for p in PAPER_RULES if p.stem == "M02")))
    assert ev.ok and ev.report.warnings


def test_catalog_covers_task_routes(ctx: DesignContext) -> None:
    cat = ctx.catalog
    targets = cat.by_target()
    assert "iron_ingot_from_smelting_raw_iron" in targets and "blocks/iron_ore" in targets
    assert set(cat.routes) == set(TASKS) and all(cat.routes.values())
    assert "iron_ingot" in cat.route_items and "diamond" in cat.vocabulary
    assert "Dependency routes" in cat.render()


# --------------------------------------------------------------------------- designers and suites


def test_sampler_suite_is_resumable_and_verifies(tmp_path: Path) -> None:
    out = tmp_path.as_posix()
    cfg = _paper_cfg(f"suite.output_dir={out}", "suite.id=samp", "suite.designer=sampler", "suite.mirrors=2")
    res = build_suite(cfg)
    assert res.created == ["M01", "M02"] and not res.failed
    root = tmp_path / "samp"
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in index] == ["M01", "M02"]
    assert index[0]["changed_actions"] != index[1]["changed_actions"]
    for mid in ("M01", "M02"):
        assert {"manifest.json", "pack.zip", "report.json", "sheet.md"} <= {p.name for p in (root / "mirrors" / mid).iterdir()}
    again = build_suite(cfg)
    assert again.kept == ["M01", "M02"] and not again.created
    r = CliRunner().invoke(main, ["-c", str(PRESET), "--set", f"suite.output_dir={out}", "--set", "suite.id=samp", "suite", "verify"])
    assert r.exit_code == 0, r.output
    assert "2 mirrors, 0 problems" in r.output


def test_llm_designer_loop_with_scripted_model(ctx: DesignContext) -> None:
    def response(changes: list[dict], summary: str) -> dict:
        return {"schema_version": "1.0", "kind": "mirror", "design_summary": summary, "resolved_feedback": [],
                "spec": {"selected_tasks": TASKS, "changes": changes}}

    swap = [
        {"op": "recipe_output", "target": "iron_ingot_from_smelting_raw_iron", "params": {"item": "copper_ingot"}},
        {"op": "recipe_output", "target": "copper_ingot_from_smelting_raw_copper", "params": {"item": "iron_ingot"}},
        {"op": "recipe_output", "target": "stick", "params": {"count": 2}},
    ]
    off_route = response([{"op": "recipe_output", "target": "cake", "params": {"count": 2}}], "cake")
    good = response(swap, "iron and copper swap in the furnace; fewer sticks")
    revise = {"verdict": "revise", "hard_failures": ["c3 is unclear"], "warnings": [], "task_assessments": [],
              "change_assessments": [], "revision_instructions": ["explain c3"]}
    accept = {"verdict": "accept", "confidence": 0.8, "summary": "ok", "hard_failures": [], "warnings": [],
              "task_assessments": [{"task": t, "solvable": True} for t in TASKS], "change_assessments": [],
              "revision_instructions": []}
    client = Scripted(responses=[off_route, "```json\n" + json.dumps(good) + "\n```", revise, good, accept])
    res = LLMDesigner(ctx, client=client).design("m001", seed=1, avoid=set(), usage={})
    assert res.evaluation.ok
    assert {c.target for c in res.evaluation.manifest.changes} == {c["target"] for c in swap}
    rounds = {e["round"]: e for e in res.log}
    assert rounds[0]["seed_spec"]["changes"]  # round 0: the sampler's complete seed spec
    assert rounds[1]["static"]["verdict"] == "fail"
    assert rounds[2]["judge"]["verdict"] == "revise" and rounds[3]["judge"]["verdict"] == "accept"
    assert not client.responses
    # the static failure of round 1 and the Judge's revision reach the next Designer prompt
    assert "cake" in rounds[2]["designer_prompt"] and "route" in rounds[2]["designer_prompt"]
    assert "explain c3" in rounds[3]["designer_prompt"]
    assert res.evaluation.manifest.provenance["judge"]["verdict"] == "accept"


def test_prompts_carry_the_paper_contract(ctx: DesignContext) -> None:
    pb = PromptBuilder(ctx)
    user = pb.designer_user("M07", spec=None, static_report=None, judge_report=None,
                            existing=[{"id": "M01", "changed_actions": ["craft:stick"], "descriptions": ["fewer sticks"]}],
                            theme="Quantity scarcity")
    for section in ("## User constraints", "Mirror id: M07", "Quantity scarcity", "Dependency routes",
                    "M01", "(not run)", '"verdict": "not_run"'):
        assert section in user, section
    assert "spec" in pb.designer_system() and "Judge" in pb.judge_system()
    assert "loot_replace" in pb.operators_text()


def test_cli_add_prompt_and_accept(tmp_path: Path) -> None:
    out = tmp_path.as_posix()
    base = ["-c", str(PRESET), "--set", f"suite.output_dir={out}", "--set", "suite.id=cli"]
    run = CliRunner().invoke
    r = run(main, base + ["suite", "add", str(PAPER_RULES[0])])
    assert r.exit_code == 0 and "M01: added" in r.output, r.output

    spec = tmp_path / "round1.json"
    spec.write_text(json.dumps({"design_summary": "fewer sticks", "resolved_feedback": [], "spec": {
        "selected_tasks": TASKS, "changes": [{"op": "loot_count", "target": "blocks/iron_ore", "params": {"count": 2}}]}}),
        encoding="utf-8")
    r = run(main, base + ["design", "prompt", "designer", "--mirror", "M07", "--spec", str(spec), "--no-system"])
    assert r.exit_code == 0 and "M01" in r.output, r.output
    r = run(main, base + ["design", "prompt", "judge", "--spec", str(spec)])
    assert r.exit_code == 0 and "blocks/iron_ore" in r.output, r.output

    judge = tmp_path / "judge1.json"
    judge.write_text(json.dumps({"verdict": "revise", "hard_failures": [], "task_assessments": []}), encoding="utf-8")
    r = run(main, base + ["design", "accept", str(spec), "--mirror", "M07", "--judge-report", str(judge)])
    assert r.exit_code != 0
    judge.write_text(json.dumps({"verdict": "accept", "hard_failures": [],
                                 "task_assessments": [{"task": t, "solvable": True} for t in TASKS]}), encoding="utf-8")
    r = run(main, base + ["design", "accept", str(spec), "--mirror", "M07", "--judge-report", str(judge)])
    assert r.exit_code == 0, r.output
    r = run(main, base + ["suite", "verify"])
    assert r.exit_code == 0 and "2 mirrors, 0 problems" in r.output, r.output
