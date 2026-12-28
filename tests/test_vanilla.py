"""VanillaData, DataView and LootEvaluator over a tiny fake data-generator output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mirrorcraft.rules.vanilla import MARKER, VanillaData, VanillaDataMissing
from mirrorcraft.rules.loot import LootEvaluator
from mirrorcraft.rules.view import DataView, PackFiles


def _put(root: Path, rel: str, data: object) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def fake_vanilla(root: Path) -> Path:
    _put(root, MARKER, {"version": "1.19", "jar_sha256": "x"})
    reg = lambda names: {"entries": {f"minecraft:{n}": {"protocol_id": i} for i, n in enumerate(names)}}  # noqa: E731
    _put(
        root,
        "reports/registries.json",
        {
            "minecraft:item": reg(["oak_log", "birch_log", "oak_planks", "stick", "iron_ingot", "raw_iron", "iron_pickaxe", "iron_ore"]),
            "minecraft:block": reg(["oak_log", "iron_ore", "stone"]),
            "minecraft:entity_type": reg(["cow"]),
        },
    )
    d = "data/minecraft"
    _put(root, f"{d}/tags/items/logs.json", {"values": ["#minecraft:oak_logs", "minecraft:birch_log"]})
    _put(root, f"{d}/tags/items/oak_logs.json", {"values": ["minecraft:oak_log"]})
    _put(root, f"{d}/tags/blocks/needs_stone_tool.json", {"values": ["minecraft:iron_ore"]})
    _put(
        root,
        f"{d}/recipes/oak_planks.json",
        {"type": "minecraft:crafting_shapeless", "ingredients": [{"tag": "minecraft:oak_logs"}], "result": {"item": "minecraft:oak_planks", "count": 4}},
    )
    _put(
        root,
        f"{d}/recipes/iron_pickaxe.json",
        {
            "type": "minecraft:crafting_shaped",
            "pattern": ["XXX", " # ", " # "],
            "key": {"#": {"item": "minecraft:stick"}, "X": {"item": "minecraft:iron_ingot"}},
            "result": {"item": "minecraft:iron_pickaxe"},
        },
    )
    _put(
        root,
        f"{d}/recipes/iron_ingot_from_smelting_raw_iron.json",
        {"type": "minecraft:smelting", "ingredient": {"item": "minecraft:raw_iron"}, "result": "minecraft:iron_ingot", "cookingtime": 200},
    )
    _put(
        root,
        f"{d}/loot_tables/blocks/iron_ore.json",
        {
            "type": "minecraft:block",
            "pools": [
                {
                    "rolls": 1,
                    "entries": [
                        {
                            "type": "minecraft:alternatives",
                            "children": [
                                {
                                    "type": "minecraft:item",
                                    "name": "minecraft:iron_ore",
                                    "conditions": [
                                        {
                                            "condition": "minecraft:match_tool",
                                            "predicate": {"enchantments": [{"enchantment": "minecraft:silk_touch"}]},
                                        }
                                    ],
                                },
                                {"type": "minecraft:item", "name": "minecraft:raw_iron"},
                            ],
                        }
                    ],
                }
            ],
        },
    )
    return root


def test_missing_marker(tmp_path: Path) -> None:
    with pytest.raises(VanillaDataMissing, match="rules vanilla"):
        VanillaData(tmp_path)


def test_registries_recipes_and_tags(tmp_path: Path) -> None:
    v = VanillaData(fake_vanilla(tmp_path))
    assert v.version == "1.19"
    assert "raw_iron" in v.items and "stone" in v.blocks and v.entities == {"cow"}
    assert v.tag("items", "logs") == {"oak_log", "birch_log"}
    assert v.tag("items", "#minecraft:oak_logs") == {"oak_log"}
    assert v.tags_containing("blocks", "iron_ore") == ["needs_stone_tool"]
    with pytest.raises(KeyError):
        v.tag("items", "nope")

    view = DataView(v)
    assert set(view.recipes_producing("iron_ingot")) == {"iron_ingot_from_smelting_raw_iron"}
    assert set(view.recipes_using("stick")) == {"iron_pickaxe"}
    assert set(view.recipes_using("oak_log")) == {"oak_planks"}
    assert view.recipe_result(v.recipes["oak_planks"]) == ("oak_planks", 4)
    assert view.recipe_result(v.recipes["iron_ingot_from_smelting_raw_iron"]) == ("iron_ingot", 1)
    inputs = view.recipe_inputs(v.recipes["iron_pickaxe"])
    assert sorted(len(s) for s in inputs) == [1] * 5 and inputs.count(frozenset({"iron_ingot"})) == 3
    assert view.recipe_grid(v.recipes["iron_pickaxe"]) == (3, 3)
    assert view.recipe_grid(v.recipes["oak_planks"]) == (2, 2)


def test_pack_overlay(tmp_path: Path) -> None:
    v = VanillaData(fake_vanilla(tmp_path))
    pack = PackFiles(
        {
            "pack.mcmeta": "{}",
            "data/minecraft/recipes/oak_planks.json": '{"type": "minecraft:crafting_shapeless", "ingredients": [{"item": "minecraft:oak_log"}], "result": {"item": "minecraft:stick", "count": 2}}',
            "data/mirrorcraft/recipes/extra.json": '{"type": "minecraft:smelting", "ingredient": {"item": "minecraft:stick"}, "result": "minecraft:iron_ingot"}',
            "data/minecraft/tags/items/logs.json": '{"replace": false, "values": ["minecraft:stick"]}',
            "data/minecraft/tags/blocks/needs_stone_tool.json": '{"replace": true, "values": ["minecraft:stone"]}',
            "data/minecraft/recipes/broken.json": "{not json",
        }
    )
    assert pack.errors and "broken.json" in pack.errors[0]
    view = DataView(v, pack)
    assert view.recipe_result(view.recipes["oak_planks"]) == ("stick", 2)
    assert set(view.recipes_producing("iron_ingot")) == {"iron_ingot_from_smelting_raw_iron", "mirrorcraft:extra"}
    assert view.tag("items", "logs") == {"oak_log", "birch_log", "stick"}
    assert view.tag("blocks", "needs_stone_tool") == {"stone"}
    assert DataView(v).tag("blocks", "needs_stone_tool") == {"iron_ore"}


def test_loot_evaluation(tmp_path: Path) -> None:
    v = VanillaData(fake_vanilla(tmp_path))
    # silk touch branch is skipped; the plain branch drops raw iron
    assert LootEvaluator(DataView(v)).evaluate("blocks/iron_ore") == {"raw_iron": 1.0}
    assert LootEvaluator(DataView(v)).evaluate("blocks/missing") == {}
    pack = PackFiles(
        {
            "data/minecraft/loot_tables/blocks/iron_ore.json": """{"pools": [
                {"rolls": 1, "entries": [{"type": "minecraft:item", "name": "minecraft:gold_nugget",
                  "functions": [{"function": "minecraft:set_count", "count": {"type": "minecraft:uniform", "min": 1, "max": 3}}]}]},
                {"rolls": 1, "conditions": [{"condition": "minecraft:random_chance", "chance": 0.5}],
                 "entries": [{"type": "minecraft:item", "name": "minecraft:stick"}]}]}"""
        }
    )
    assert LootEvaluator(DataView(v, pack)).evaluate("blocks/iron_ore") == {"gold_nugget": 2.0, "stick": 0.5}
