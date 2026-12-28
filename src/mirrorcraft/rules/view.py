"""A data view: vanilla data with a datapack's files laid over it, as the server would load it.

Static analysis always runs on a view of the *compiled* pack, so whatever produced the pack
(rule operators, an LLM, a hand-written pack) is checked the same way.

Ids in the ``minecraft`` namespace are written without the prefix (``iron_pickaxe``); other
namespaces keep it (``mirrorcraft:extra_route``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from functools import cached_property
from typing import Any

from mirrorcraft.rules.vanilla import VanillaData

_DATA_PATH = re.compile(r"^data/([a-z0-9_.-]+)/(recipes|loot_tables|tags|advancements|functions|predicates|item_modifiers)/(.+)\.json$")


def short_id(ns_id: str) -> str:
    """``minecraft:x`` -> ``x``; other namespaces unchanged."""
    return ns_id[10:] if ns_id.startswith("minecraft:") else ns_id


def full_id(sid: str) -> str:
    return sid if ":" in sid else f"minecraft:{sid}"


def is_disabled_recipe(recipe: Any) -> bool:
    """The usual way to delete a recipe in a datapack: override it with barrier -> barrier."""
    if not isinstance(recipe, dict):
        return False
    result = recipe.get("result")
    item = result if isinstance(result, str) else result.get("item") if isinstance(result, dict) else None
    ings = recipe.get("ingredients") or ([recipe["ingredient"]] if "ingredient" in recipe else [])
    return short_id(str(item)) == "barrier" and bool(ings) and all(
        isinstance(i, dict) and short_id(str(i.get("item", ""))) == "barrier" for i in ings
    )


def _key(namespace: str, path: str) -> str:
    return path if namespace == "minecraft" else f"{namespace}:{path}"


class PackFiles:
    """Parsed JSON files of a datapack, grouped by data type."""

    def __init__(self, files: Mapping[str, bytes | str] | None = None) -> None:
        self.recipes: dict[str, dict[str, Any]] = {}
        self.loot_tables: dict[str, dict[str, Any]] = {}
        self.tags: dict[str, dict[str, Any]] = {}
        self.advancements: dict[str, dict[str, Any]] = {}
        self.other: list[str] = []
        self.errors: list[str] = []
        for name, raw in sorted((files or {}).items()):
            m = _DATA_PATH.match(name)
            if not m:
                if name != "pack.mcmeta" and not name.endswith("/"):
                    self.other.append(name)
                continue
            ns, kind, path = m.groups()
            try:
                data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self.errors.append(f"{name}: invalid JSON ({exc})")
                continue
            key = _key(ns, path)
            if kind == "recipes":
                self.recipes[key] = data
            elif kind == "loot_tables":
                self.loot_tables[key] = data
            elif kind == "tags":
                self.tags[key] = data
            elif kind == "advancements":
                self.advancements[key] = data
            else:
                self.other.append(name)


class DataView:
    """Effective recipes, loot tables and tags of vanilla + one pack."""

    def __init__(self, vanilla: VanillaData, pack: PackFiles | None = None) -> None:
        self.vanilla = vanilla
        self.pack = pack or PackFiles()

    # ------------------------------------------------------------------ raw tables

    @cached_property
    def recipes(self) -> dict[str, dict[str, Any]]:
        """Effective recipes; ones the pack disables (barrier -> barrier) are left out."""
        merged = {**self.vanilla.recipes, **self.pack.recipes}
        return {rid: r for rid, r in merged.items() if not is_disabled_recipe(r)}

    @cached_property
    def loot_tables(self) -> dict[str, dict[str, Any]]:
        return {**self.vanilla.loot_tables, **self.pack.loot_tables}

    @cached_property
    def advancements(self) -> dict[str, dict[str, Any]]:
        return {**self.vanilla.advancements, **self.pack.advancements}

    @property
    def items(self) -> frozenset[str]:
        return self.vanilla.items

    @property
    def blocks(self) -> frozenset[str]:
        return self.vanilla.blocks

    @property
    def entities(self) -> frozenset[str]:
        return self.vanilla.entities

    # ------------------------------------------------------------------ tags

    def _tag_entries(self, kind: str, name: str) -> list[Any] | None:
        """Raw values after datapack merging (``replace: false`` appends, ``true`` overrides)."""
        key_v = f"{kind}/{name}" if ":" not in name else None
        base = self.vanilla.raw_tags.get(key_v) if key_v else None
        ns, _, path = full_id(name).partition(":")
        over = self.pack.tags.get(_key(ns, f"{kind}/{path}"))
        if base is None and over is None:
            return None
        values = list(base.get("values", [])) if base else []
        if over is not None:
            values = list(over.get("values", [])) if over.get("replace") else values + list(over.get("values", []))
        return values

    def tag(self, kind: str, name: str) -> frozenset[str]:
        return frozenset(self._resolve(kind, short_id(name.lstrip("#")), ()))

    def _resolve(self, kind: str, name: str, seen: tuple[str, ...]) -> Iterator[str]:
        values = self._tag_entries(kind, name)
        if values is None:
            raise KeyError(f"unknown {kind} tag {name!r}")
        for value in values:
            ref = value["id"] if isinstance(value, dict) else value
            required = not isinstance(value, dict) or value.get("required", True)
            if ref.startswith("#"):
                inner = short_id(ref[1:])
                if inner in seen:
                    continue
                try:
                    yield from self._resolve(kind, inner, (*seen, name))
                except KeyError:
                    if required:
                        raise
            else:
                yield short_id(ref)

    def has_tag(self, kind: str, name: str) -> bool:
        try:
            self.tag(kind, name)
        except KeyError:
            return False
        return True

    # ------------------------------------------------------------------ recipes

    def ingredient_options(self, ingredient: Any) -> frozenset[str]:
        if isinstance(ingredient, list):
            out: set[str] = set()
            for alt in ingredient:
                out |= self.ingredient_options(alt)
            return frozenset(out)
        if isinstance(ingredient, dict):
            if "item" in ingredient:
                return frozenset({short_id(ingredient["item"])})
            if "tag" in ingredient:
                try:
                    return self.tag("items", ingredient["tag"])
                except KeyError:
                    return frozenset()
        return frozenset()

    @staticmethod
    def recipe_type(recipe: dict[str, Any]) -> str:
        return short_id(str(recipe.get("type", "")))

    @staticmethod
    def recipe_result(recipe: dict[str, Any]) -> tuple[str, int] | None:
        result = recipe.get("result")
        if isinstance(result, str):
            return short_id(result), 1
        if isinstance(result, dict) and "item" in result:
            return short_id(result["item"]), int(result.get("count", 1))
        return None

    def recipe_inputs(self, recipe: dict[str, Any]) -> list[frozenset[str]]:
        kind = self.recipe_type(recipe)
        if kind == "crafting_shaped":
            key = {k: self.ingredient_options(v) for k, v in recipe.get("key", {}).items()}
            return [key.get(c, frozenset()) for row in recipe.get("pattern", []) for c in row if c != " "]
        if kind == "crafting_shapeless":
            return [self.ingredient_options(i) for i in recipe.get("ingredients", [])]
        if kind in {"smelting", "blasting", "smoking", "campfire_cooking", "stonecutting"}:
            return [self.ingredient_options(recipe.get("ingredient"))]
        if kind == "smithing":
            return [self.ingredient_options(recipe.get("base")), self.ingredient_options(recipe.get("addition"))]
        return []

    @staticmethod
    def recipe_grid(recipe: dict[str, Any]) -> tuple[int, int]:
        """(width, height) a crafting recipe needs; shapeless recipes fit any grid with room."""
        if DataView.recipe_type(recipe) == "crafting_shaped":
            pattern = recipe.get("pattern", [])
            return (max((len(r) for r in pattern), default=0), len(pattern))
        n = len(recipe.get("ingredients", []))
        return (2, 2) if n <= 4 else (3, 3)

    def recipes_producing(self, item: str) -> dict[str, dict[str, Any]]:
        item = short_id(item)
        return {rid: r for rid, r in self.recipes.items() if (res := self.recipe_result(r)) and res[0] == item}

    def recipes_using(self, item: str) -> dict[str, dict[str, Any]]:
        item = short_id(item)
        return {rid: r for rid, r in self.recipes.items() if any(item in slot for slot in self.recipe_inputs(r))}
