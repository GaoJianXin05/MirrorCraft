from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from mirrorcraft.core.hashing import canonical_json, hash_obj, sha256_tree
from mirrorcraft.core.lockfile import Lockfile
from mirrorcraft.core.records import EpisodeKey, JsonlWriter, read_jsonl
from mirrorcraft.core.registry import Registry, RegistryError


def test_registry_register_get_and_errors() -> None:
    reg: Registry[type] = Registry("test_things")

    @reg.register()
    class Alpha:
        pass

    @reg.register("beta")
    class Whatever:
        pass

    assert reg.get("Alpha") is Alpha and reg.get("beta") is Whatever
    assert reg.names() == ["Alpha", "beta"] and "beta" in reg and len(reg) == 2
    with pytest.raises(RegistryError, match="already registered"):
        reg.add("beta", int)
    reg.add("beta", int, override=True)
    assert reg.get("beta") is int
    with pytest.raises(RegistryError, match="available: Alpha, beta"):
        reg.get("gamma")


def test_tree_hash_is_deterministic_and_content_sensitive(tmp_path: Path) -> None:
    root = tmp_path / "pack"
    (root / "data" / "x").mkdir(parents=True)
    (root / "pack.mcmeta").write_text("{}", encoding="utf-8")
    (root / "data" / "x" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    first = sha256_tree(root)
    assert sha256_tree(root) == first
    (root / "data" / "x" / "a.json").write_text('{"a": 2}', encoding="utf-8")
    second = sha256_tree(root)
    assert second != first
    (root / "notes.log").write_text("noise", encoding="utf-8")
    assert sha256_tree(root) != second
    assert sha256_tree(root, exclude=["*.log"]) == second


def test_canonical_json_ignores_key_order() -> None:
    assert canonical_json({"b": 1, "a": [Path("x/y"), {2, 1}]}) == '{"a":["x/y",[1,2]],"b":1}'
    assert hash_obj({"a": 1, "b": 2}) == hash_obj({"b": 2, "a": 1})
    assert len(hash_obj({}, length=12)) == 12


def test_lockfile_detects_changes(tmp_path: Path) -> None:
    pack = tmp_path / "packs" / "m01"
    pack.mkdir(parents=True)
    (pack / "pack.mcmeta").write_text("{}", encoding="utf-8")
    prompt = tmp_path / "prompt.md"
    prompt.write_text("hello", encoding="utf-8")
    lock = Lockfile.build({"m01": (pack, "datapack"), "prompt": (prompt, "prompt")}, root=tmp_path)
    assert lock.entries["m01"].path == "packs/m01"
    assert lock.verify(tmp_path) == []

    lock.save(tmp_path / "mirrorcraft.lock.json")
    loaded = Lockfile.load(tmp_path / "mirrorcraft.lock.json")
    prompt.write_text("changed", encoding="utf-8")
    (pack / "pack.mcmeta").unlink()
    (pack / "other.json").write_text("{}", encoding="utf-8")
    problems = loaded.verify(tmp_path)
    assert problems == ["m01: content changed (packs/m01)", "prompt: content changed (prompt.md)"]


def _key(**kw: object) -> EpisodeKey:
    base = dict(
        benchmark="b", world="plains-1", condition="mirror", suite="m01", task="diamond",
        agent="react", model="m", budget=50, repetition=0,
    )
    base.update(kw)
    return EpisodeKey.model_validate(base)


def test_episode_ids_are_stable_and_paired() -> None:
    key = _key()
    assert key.id == _key().id and key.id.startswith("ep_")
    assert key.id != _key(repetition=1).id
    twin = key.vanilla_twin()
    assert twin.condition == "vanilla" and twin.suite is None
    assert twin.world == key.world and twin.task == key.task
    with pytest.raises(ValidationError):
        _key(condition="vanilla")  # vanilla with a suite
    with pytest.raises(ValidationError):
        _key(suite=None)  # mirror without a suite
    with pytest.raises(ValidationError):
        _key(condition="vanilla", suite=None, disclosed=True)


def test_jsonl_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "ep.jsonl"
    with JsonlWriter(path) as writer:
        writer.write({"t": "start", "path": Path("a/b")})
        writer.write(_key())
    rows = list(read_jsonl(path))
    assert rows[0] == {"t": "start", "path": "a/b"}
    assert rows[1]["suite"] == "m01"


def test_task_score_uses_the_papers_milestone_values() -> None:
    from mirrorcraft.tasks import BUILTIN_TASKS, TaskSpec

    ench = BUILTIN_TASKS["enchantment"]
    assert ench.progress_value(set()) == 0
    assert ench.progress_value({"minecraft:story/mine_stone", "minecraft:story/smelt_iron"}) == 45
    # a changed route that skips a milestone still gets the deepest one (paper Section 3.4)
    assert ench.progress_value({"minecraft:story/enchant_item"}) == 100
    assert BUILTIN_TASKS["iron_armor"].progress_value({"minecraft:story/upgrade_tools"}) == 35
    even = TaskSpec(id="t", goal="g", milestones=["a:b", "a:c"])
    assert even.progress_value({"a:b"}) == 50
    with pytest.raises(ValueError):
        TaskSpec(id="t", goal="g", milestones=["a:b", "a:c"], values=[60, 50])
