"""Designer/Judge plumbing and manifests: no Minecraft data needed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.design.llm import judge_accepts
from mirrorcraft.design.suite import mirror_ids
from mirrorcraft.llm import LLMError, Scripted, extract_json
from mirrorcraft.rules.manifest import ChangeSpec, ManifestError, RuleManifest, _fill, target_names
from mirrorcraft.rules.operators import OPERATORS, get_operator

TASKS = ["iron_armor", "diamond", "enchantment"]


# --------------------------------------------------------------------------- LLM helpers


def test_extract_json_fenced_bare_and_escaped() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": {"b": [1, 2]}} trailing') == {"a": {"b": [1, 2]}}
    # braces and escaped quotes inside strings do not confuse the scanner
    text = 'x {"s": "a } \\" {", "n": 2} y'
    assert extract_json(text) == {"s": 'a } " {', "n": 2}
    with pytest.raises(LLMError):
        extract_json("no json here")


def test_scripted_client_replays_and_runs_out() -> None:
    client = Scripted(responses=[{"a": 1}, "plain"])
    assert json.loads(client.complete("sys", [{"role": "user", "content": "q"}]).text) == {"a": 1}
    assert client.complete("sys", []).text == "plain"
    assert len(client.calls) == 2
    with pytest.raises(LLMError):
        client.complete("sys", [])


def test_judge_acceptance_rule() -> None:
    good = {"verdict": "accept", "hard_failures": [], "task_assessments": [{"task": t, "solvable": True} for t in TASKS]}
    assert judge_accepts(good, TASKS) == (True, "accepted")
    assert not judge_accepts({**good, "verdict": "revise"}, TASKS)[0]
    assert not judge_accepts({**good, "hard_failures": ["x"]}, TASKS)[0]
    partial = {**good, "task_assessments": good["task_assessments"][:2]}
    ok, why = judge_accepts(partial, TASKS)
    assert not ok and "enchantment" in why
    unsolvable = {**good, "task_assessments": [{"task": t, "solvable": t != "diamond"} for t in TASKS]}
    assert not judge_accepts(unsolvable, TASKS)[0]


# --------------------------------------------------------------------------- manifests


def test_change_targets_and_placeholders() -> None:
    c = ChangeSpec(op="loot_replace", target=["blocks/oak_log", "blocks/dark_oak_log"], params={"item": "{prefix}_planks"})
    assert c.targets == ["blocks/oak_log", "blocks/dark_oak_log"]
    assert target_names("blocks/dark_oak_log") == {"name": "dark_oak_log", "prefix": "dark_oak"}
    assert target_names("minecraft:stick") == {"name": "stick", "prefix": "stick"}
    assert _fill({"item": "{prefix}_planks", "n": [1, "{name}"]}, target_names("blocks/oak_log")) == {
        "item": "oak_planks", "n": [1, "oak_log"]
    }
    assert ChangeSpec(op="recipe_output", target="stick").targets == ["stick"]


def test_manifest_ids_hash_and_designer_response(tmp_path: Path) -> None:
    m = RuleManifest(id="M01", selected_tasks=TASKS, changes=[
        {"op": "recipe_output", "target": "stick", "params": {"count": 2}},
        {"op": "loot_count", "target": "blocks/iron_ore", "params": {"count": 2}},
    ])
    assert [c.id for c in m.changes] == ["c1", "c2"]
    same = m.model_copy(update={"design_summary": "different words", "provenance": {"x": 1}})
    assert same.content_hash() == m.content_hash()
    other = RuleManifest(id="M01", selected_tasks=TASKS, changes=[{"op": "recipe_output", "target": "stick", "params": {"count": 3}}])
    assert other.content_hash() != m.content_hash()
    assert [g.id for g in m.rule_groups()] == ["c1", "c2"]

    response = {"design_summary": "s", "resolved_feedback": [], "spec": {"selected_tasks": TASKS, "changes": [
        {"op": "recipe_output", "target": "stick", "params": {"count": 2}}]}}
    parsed = RuleManifest.from_data(response)
    assert parsed.id == "draft" and parsed.design_summary == "s" and len(parsed.changes) == 1

    for suffix in (".json", ".yaml"):
        path = tmp_path / f"m{suffix}"
        if suffix == ".json":
            m.save(path)
        else:
            path.write_text("id: M01\nselected_tasks: [diamond]\nchanges:\n  - {op: recipe_output, target: stick, params: {count: 2}}\n", encoding="utf-8")
        assert RuleManifest.load(path).id == "M01"

    with pytest.raises(ManifestError):
        RuleManifest.from_data({"id": "bad id!", "changes": []})
    with pytest.raises(ManifestError):
        RuleManifest.from_data({"id": "x", "changes": [{"id": "a", "op": "o", "target": "t"}, {"id": "a", "op": "o", "target": "t"}]})


def test_every_operator_documents_itself() -> None:
    names = OPERATORS.names()
    assert {"recipe_output", "process_output", "loot_replace", "tool_tier", "recipe_exclude"} <= set(names)
    for name in names:
        op = get_operator(name)
        assert op.summary, name
        assert op.example and op.example["op"] == name, name
        assert op.signature(), name
        op.Params.model_validate(op.example.get("params", {}))


def test_mirror_ids_and_suite_config() -> None:
    assert mirror_ids(3) == ["m001", "m002", "m003"]
    assert mirror_ids(2, "M{index:02d}") == ["M01", "M02"]
    cfg = MirrorCraftConfig.model_validate({"suite": {"id": "s1", "mirrors": 4, "tasks": ["diamond"]}})
    assert cfg.suite.mirrors == 4
    with pytest.raises(Exception):
        MirrorCraftConfig.model_validate({"suite": {"id": "bad id"}})
    with pytest.raises(Exception):
        MirrorCraftConfig.model_validate({"suite": {"id_format": "no-index"}})
