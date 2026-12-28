"""Rule operators: small, interpretable edits that compile to standard datapack files.

Each operator edits one target (a recipe, a loot table or a block's tool tier) through the
working copy of the pack, so several changes to the same file compose in manifest order.
Operators are a plugin registry (``mirrorcraft.operators`` entry point group): a community
operator only needs a name, a parameter model and an ``apply``.
"""

from __future__ import annotations

import copy
import json
import random
import types
import typing
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mirrorcraft.core.registry import Registry
from mirrorcraft.rules.view import DataView, full_id, short_id

ITEM_ID = r"^[a-z0-9_]+(:[a-z0-9_/.]+)?$"


class OperatorError(ValueError):
    """An operator cannot be applied with these arguments."""


class PackBuilder:
    """Working copy of a pack's data files (``{path: json}``), seeded lazily from vanilla."""

    def __init__(self, vanilla_view: DataView) -> None:
        self.view = vanilla_view
        self.files: dict[str, Any] = {}

    @staticmethod
    def recipe_path(rid: str) -> str:
        ns, _, path = full_id(rid).partition(":")
        return f"data/{ns}/recipes/{path}.json"

    @staticmethod
    def loot_path(table: str) -> str:
        ns, _, path = full_id(table).partition(":")
        return f"data/{ns}/loot_tables/{path}.json"

    @staticmethod
    def tag_path(kind: str, name: str) -> str:
        ns, _, path = full_id(name).partition(":")
        return f"data/{ns}/tags/{kind}/{path}.json"

    def recipe(self, rid: str) -> dict[str, Any]:
        path = self.recipe_path(rid)
        if path not in self.files:
            if rid not in self.view.recipes:
                raise OperatorError(f"unknown recipe {rid!r}")
            self.files[path] = copy.deepcopy(self.view.recipes[rid])
        return self.files[path]

    def set_recipe(self, rid: str, data: dict[str, Any]) -> None:
        self.files[self.recipe_path(rid)] = data

    def loot(self, table: str) -> dict[str, Any]:
        path = self.loot_path(table)
        if path not in self.files:
            if table not in self.view.loot_tables:
                raise OperatorError(f"unknown loot table {table!r}")
            self.files[path] = copy.deepcopy(self.view.loot_tables[table])
        return self.files[path]

    def set_loot(self, table: str, data: dict[str, Any]) -> None:
        self.files[self.loot_path(table)] = data

    def tag_values(self, kind: str, name: str) -> list[str]:
        path = self.tag_path(kind, name)
        if path in self.files:
            return list(self.files[path]["values"])
        try:
            return sorted(full_id(v) for v in self.view.tag(kind, name))
        except KeyError:
            return []

    def set_tag(self, kind: str, name: str, values: list[str]) -> None:
        self.files[self.tag_path(kind, name)] = {"replace": True, "values": sorted(set(values))}


def _annotation(tp: Any) -> str:
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is Annotated:
        return _annotation(args[0])
    if origin is Literal:
        return "|".join(json.dumps(a) for a in args)
    if origin in (typing.Union, types.UnionType):
        return " | ".join(_annotation(a) for a in args if a is not type(None)) + (" | null" if type(None) in args else "")
    if origin is list:
        return f"[{_annotation(args[0])}]"
    if origin is dict:
        return f"{{{_annotation(args[0])}: {_annotation(args[1])}}}"
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return "{" + ", ".join(f"{k}: {_annotation(f.annotation)}" for k, f in tp.model_fields.items()) + "}"
    return getattr(tp, "__name__", str(tp))


class Operator:
    name: ClassVar[str]
    target_kind: ClassVar[Literal["recipe", "loot_table", "block"]]
    summary: ClassVar[str]
    Params: ClassVar[type[BaseModel]]
    example: ClassVar[dict[str, Any] | None] = None
    """A complete example change ``{op, target, params}`` for documentation and prompts."""
    notes: ClassVar[str] = ""
    """Pitfalls and design advice, shown in ``rules ops`` and the Designer prompt."""

    def signature(self) -> str:
        """Readable parameter list, e.g. ``item: str | null = None, count: int | null = None``."""
        parts = []
        for name, f in self.Params.model_fields.items():
            text = f"{f.alias or name}: {_annotation(f.annotation)}"
            if not f.is_required():
                text += f" = {json.dumps(f.default)}"
            parts.append(text)
        return ", ".join(parts) or "(none)"

    def check_target(self, view: DataView, target: str) -> None:
        if self.target_kind == "recipe" and target not in view.recipes:
            raise OperatorError(f"{self.name}: unknown recipe {target!r}")
        if self.target_kind == "loot_table" and target not in view.loot_tables:
            raise OperatorError(f"{self.name}: unknown loot table {target!r}")
        if self.target_kind == "block" and target not in view.blocks:
            raise OperatorError(f"{self.name}: unknown block {target!r}")

    def items(self, params: BaseModel) -> list[str]:
        """Item ids the parameters refer to (checked against the item registry)."""
        return item_refs(params)

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        raise NotImplementedError

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        """Random parameters for batch generation (None: operator does not fit the target)."""
        return None

    def params_schema(self) -> dict[str, Any]:
        return self.Params.model_json_schema()


OPERATORS: Registry[Operator] = Registry("operators")


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


def item_refs(params: BaseModel) -> list[str]:
    """Every item id named by fields declared with the ``ITEM_ID`` pattern (recursively)."""
    out: list[str] = []
    for name, f in type(params).model_fields.items():
        value = getattr(params, name)
        if isinstance(value, str) and any(getattr(m, "pattern", None) == ITEM_ID for m in f.metadata):
            out.append(value)
        for v in value if isinstance(value, list) else [value]:
            if isinstance(v, BaseModel):
                out += item_refs(v)
    return out


def _item(value: str) -> str:
    return short_id(value)


# ---------------------------------------------------------------------------- recipes


class RecipeOutputParams(_Params):
    item: str | None = Field(default=None, pattern=ITEM_ID, description="new result item (default: unchanged)")
    count: int | None = Field(default=None, ge=1, le=64, description="new result count (default: unchanged)")


@OPERATORS.register("recipe_output")
class RecipeOutput(Operator):
    name = "recipe_output"
    example = {"op": "recipe_output", "target": "stick", "params": {"count": 2}}
    target_kind = "recipe"
    summary = "Change what a crafting or processing recipe produces (item and/or count)."
    notes = 'Cooking recipes (smelting, blasting, smoking) always yield one item in 1.19, so only `item` can change there; change counts upstream (drops, crafting) instead. Keep replacements in the same item family or make them a swap so the change is interpretable.'
    Params = RecipeOutputParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: RecipeOutputParams = params  # type: ignore[assignment]
        if p.item is None and p.count is None:
            raise OperatorError("recipe_output needs item or count")
        recipe = pack.recipe(target)
        result = recipe.get("result")
        if isinstance(result, str):  # processing recipes: result is an id, count is always 1
            if p.count not in (None, 1):
                raise OperatorError("processing recipes always produce one item in 1.19")
            recipe["result"] = full_id(p.item) if p.item else result
        else:
            result = dict(result)
            if p.item:
                result["item"] = full_id(p.item)
            if p.count:
                result["count"] = p.count
            recipe["result"] = result

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        recipe = view.recipes[target]
        res = view.recipe_result(recipe)
        if res is None:
            return None
        item, count = res
        if isinstance(recipe.get("result"), str) or rng.random() < 0.6:
            choices = [v for v in vocab if v != item]
            return {"item": rng.choice(choices)} if choices else None
        options = [c for c in (1, 2, 3, 4, 6, 8) if c != count]
        return {"count": rng.choice(options)}


class RecipeIngredientParams(_Params):
    replace: str = Field(pattern=ITEM_ID, description="an item the recipe currently accepts")
    with_: str = Field(alias="with", pattern=ITEM_ID, description="the item it requires instead")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def _swap_ingredient(node: Any, view: DataView, old: str, new: str) -> tuple[Any, int]:
    """Replace every ingredient that accepts ``old`` with exactly ``new``."""
    if isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node) and any(old in view.ingredient_options(x) for x in node):
            return {"item": full_id(new)}, 1
        hits = 0
        out = []
        for x in node:
            y, n = _swap_ingredient(x, view, old, new)
            out.append(y)
            hits += n
        return out, hits
    if isinstance(node, dict) and ("item" in node or "tag" in node):
        if old in view.ingredient_options(node):
            return {"item": full_id(new)}, 1
    return node, 0


@OPERATORS.register("recipe_ingredient")
class RecipeIngredient(Operator):
    name = "recipe_ingredient"
    example = {"op": "recipe_ingredient", "target": "furnace", "params": {"replace": "cobblestone", "with": "cobbled_deepslate"}}
    target_kind = "recipe"
    summary = "Make a recipe require a different input item in place of one it accepts now."
    notes = 'Every slot that accepts `replace` then accepts exactly `with`. Pick a sibling the agent can find on its route (cobbled deepslate for cobblestone, a specific planks type), or the recipe becomes a dead end.'
    Params = RecipeIngredientParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: RecipeIngredientParams = params  # type: ignore[assignment]
        recipe = pack.recipe(target)
        old, new = _item(p.replace), _item(p.with_)
        hits = 0
        for field in ("key", "ingredients", "ingredient", "base", "addition"):
            if field not in recipe:
                continue
            if field == "key":
                for k, v in list(recipe["key"].items()):
                    recipe["key"][k], n = _swap_ingredient(v, pack.view, old, new)
                    hits += n
            else:
                recipe[field], n = _swap_ingredient(recipe[field], pack.view, old, new)
                hits += n
        if not hits:
            raise OperatorError(f"recipe {target} does not accept {old}")

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        slots = [s for s in view.recipe_inputs(view.recipes[target]) if s]
        if not slots:
            return None
        current = sorted(rng.choice(slots))
        old = current[0]
        choices = [v for v in vocab if v not in current]
        return {"replace": old, "with": rng.choice(choices)} if choices else None


class RecipeExcludeParams(_Params):
    item: str = Field(pattern=ITEM_ID, description="an input the recipe accepts now and should no longer accept")


def _exclude_option(node: Any, view: DataView, item: str) -> tuple[Any, int]:
    """Drop ``item`` from one ingredient (item, tag or list of alternatives)."""
    options = view.ingredient_options(node)
    if item not in options:
        return node, 0
    remaining = sorted(options - {item})
    if not remaining:
        raise OperatorError(f"{item} is the only accepted input of an ingredient; use recipe_remove instead")
    alts = [{"item": full_id(i)} for i in remaining]
    return (alts[0] if len(alts) == 1 else alts), 1


@OPERATORS.register("recipe_exclude")
class RecipeExclude(Operator):
    name = "recipe_exclude"
    example = {"op": "recipe_exclude", "target": "iron_nugget_from_smelting", "params": {"item": "iron_hoe"}}
    target_kind = "recipe"
    summary = "Stop a recipe from accepting one of its current inputs; the other inputs keep working."
    notes = 'Removes one accepted input from a recipe with several inputs (a nugget recipe that accepts many iron items). If it was the only input the recipe is disabled.'
    Params = RecipeExcludeParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: RecipeExcludeParams = params  # type: ignore[assignment]
        recipe = pack.recipe(target)
        item, hits = _item(p.item), 0
        for field in ("ingredient", "base", "addition"):
            if field in recipe:
                recipe[field], n = _exclude_option(recipe[field], pack.view, item)
                hits += n
        if isinstance(recipe.get("ingredients"), list):
            new = []
            for ing in recipe["ingredients"]:
                ing, n = _exclude_option(ing, pack.view, item)
                new.append(ing)
                hits += n
            recipe["ingredients"] = new
        for k, v in list(recipe.get("key", {}).items()):
            recipe["key"][k], n = _exclude_option(v, pack.view, item)
            hits += n
        if not hits:
            raise OperatorError(f"recipe {target} does not accept {item}")


class ProcessOutputParams(_Params):
    result: str = Field(pattern=ITEM_ID, description="what processing the target item now yields")
    stations: list[Literal["furnace", "blast_furnace", "smoker"]] = Field(min_length=1)


@OPERATORS.register("process_output")
class ProcessOutput(Operator):
    name = "process_output"
    example = {"op": "process_output", "target": "iron_hoe", "params": {"result": "iron_pickaxe", "stations": ["furnace", "blast_furnace"]}}
    target_kind = "item"
    summary = ("Processing one input item in the given stations yields a new result (it leaves any recipe "
               "that accepted it, other inputs keep working; also works when it had no recipe).")
    notes = ("Existing recipes stop accepting the target item; a new recipe is added per station, so it also "
             "works for items Vanilla cannot process (blasting a diamond hoe). Use it to build a detour through "
             "processing (paper M05) or to reroute nugget recycling.")
    Params = ProcessOutputParams

    def check_target(self, view: DataView, target: str) -> None:
        if target not in view.items:
            raise OperatorError(f"{self.name}: unknown item {target!r}")

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: ProcessOutputParams = params  # type: ignore[assignment]
        item = _item(target)
        for station in sorted(set(p.stations)):
            rtype = STATION_TYPES[station]
            for rid in sorted(pack.view.recipes):
                if full_id(DataView.recipe_type(pack.view.recipes[rid])) != rtype:
                    continue
                recipe = pack.recipe(rid)
                options = pack.view.ingredient_options(recipe.get("ingredient"))
                if item not in options:
                    continue
                if options == {item}:
                    pack.set_recipe(rid, copy.deepcopy(BARRIER_RECIPE))
                else:
                    recipe["ingredient"], _ = _exclude_option(recipe["ingredient"], pack.view, item)
            kind = rtype.split(":", 1)[1]
            pack.set_recipe(
                f"mirrorcraft:{_item(p.result).replace(':', '_')}_from_{kind}_{item.replace(':', '_')}",
                {
                    "type": rtype,
                    "ingredient": {"item": full_id(item)},
                    "result": full_id(_item(p.result)),
                    "experience": 0.1,
                    "cookingtime": 200 if station == "furnace" else 100,
                },
            )


class RecipeStationParams(_Params):
    station: Literal["furnace", "blast_furnace", "smoker"]


STATION_TYPES = {"furnace": "minecraft:smelting", "blast_furnace": "minecraft:blasting", "smoker": "minecraft:smoking"}


@OPERATORS.register("recipe_station")
class RecipeStation(Operator):
    name = "recipe_station"
    example = {"op": "recipe_station", "target": "cooked_beef", "params": {"station": "smoker"}}
    target_kind = "recipe"
    summary = "Move a processing recipe to another station (furnace, blast_furnace or smoker)."
    notes = 'Moves a cooking recipe to another station; the old station no longer accepts the input. A blast furnace needs 5 iron ingots to build, so moving iron smelting there without another iron source is a dead end.'
    Params = RecipeStationParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: RecipeStationParams = params  # type: ignore[assignment]
        recipe = pack.recipe(target)
        if DataView.recipe_type(recipe) not in {"smelting", "blasting", "smoking"}:
            raise OperatorError(f"recipe {target} is not a processing recipe")
        new_type = STATION_TYPES[p.station]
        if full_id(DataView.recipe_type(recipe)) == new_type:
            raise OperatorError(f"recipe {target} already uses the {p.station}")
        recipe["type"] = new_type
        recipe["cookingtime"] = 100 if p.station != "furnace" else 200

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        kind = view.recipe_type(view.recipes[target])
        if kind not in {"smelting", "blasting", "smoking"}:
            return None
        current = {"smelting": "furnace", "blasting": "blast_furnace", "smoking": "smoker"}[kind]
        return {"station": rng.choice([s for s in STATION_TYPES if s != current])}


BARRIER_RECIPE = {
    "type": "minecraft:crafting_shapeless",
    "ingredients": [{"item": "minecraft:barrier"}],
    "result": {"item": "minecraft:barrier"},
}


class _NoParams(_Params):
    pass


@OPERATORS.register("recipe_remove")
class RecipeRemove(Operator):
    name = "recipe_remove"
    example = {"op": "recipe_remove", "target": "iron_ingot_from_blasting_raw_iron", "params": {}}
    target_kind = "recipe"
    summary = "Disable a recipe (its usual inputs no longer produce anything)."
    notes = 'Overrides the recipe with a barrier-to-barrier recipe no survival player can use. Removing the only source of a task item is a dead end; pair it with an alternative route.'
    Params = _NoParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        pack.recipe(target)  # existence check
        pack.set_recipe(target, copy.deepcopy(BARRIER_RECIPE))


class RecipeAddParams(_Params):
    type: Literal["shaped", "shapeless", "smelting", "blasting", "smoking"]
    result: str = Field(pattern=ITEM_ID)
    count: int = Field(default=1, ge=1, le=64)
    pattern: list[str] | None = Field(default=None, description="shaped: up to 3 rows of up to 3 symbols")
    key: dict[str, str] | None = Field(default=None, description="shaped: symbol -> item")
    ingredients: list[str] | None = Field(default=None, description="shapeless: 1-9 items")
    ingredient: str | None = Field(default=None, description="processing: input item")

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and (not 1 <= len(v) <= 3 or any(not 1 <= len(r) <= 3 for r in v)):
            raise ValueError("pattern must be 1-3 rows of 1-3 symbols")
        return v


@OPERATORS.register("recipe_add")
class RecipeAdd(Operator):
    name = "recipe_add"
    example = {"op": "recipe_add", "target": "mirrorcraft:iron_from_raw_gold", "params": {"type": "smelting", "ingredient": "raw_gold", "result": "iron_ingot"}}
    target_kind = "recipe"
    summary = "Add a new recipe (target: a new id such as mirrorcraft:iron_from_gold). Only found by experimentation."
    notes = 'A new recipe is not observable on its own: an agent that keeps doing what it knows never finds it. Pair it with a change that breaks the usual route so the agent has a reason and a way to find it.'
    Params = RecipeAddParams

    def items(self, params: BaseModel) -> list[str]:
        p: RecipeAddParams = params  # type: ignore[assignment]
        inputs = [*(p.key or {}).values(), *(p.ingredients or []), *([p.ingredient] if p.ingredient else [])]
        return [p.result, *(i for i in inputs if not i.startswith("#"))]

    def check_target(self, view: DataView, target: str) -> None:
        if ":" not in target or target.startswith("minecraft:"):
            raise OperatorError("recipe_add targets a new namespaced id, e.g. mirrorcraft:my_recipe")
        if target in view.recipes:
            raise OperatorError(f"recipe {target} already exists")

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: RecipeAddParams = params  # type: ignore[assignment]
        if p.type == "shaped":
            if not p.pattern or not p.key:
                raise OperatorError("shaped recipes need pattern and key")
            symbols = {c for row in p.pattern for c in row if c != " "}
            if symbols - set(p.key):
                raise OperatorError(f"pattern symbols without key: {sorted(symbols - set(p.key))}")
            data = {
                "type": "minecraft:crafting_shaped",
                "pattern": p.pattern,
                "key": {k: {"item": full_id(v)} for k, v in sorted(p.key.items())},
                "result": {"item": full_id(p.result), "count": p.count},
            }
        elif p.type == "shapeless":
            if not p.ingredients or len(p.ingredients) > 9:
                raise OperatorError("shapeless recipes need 1-9 ingredients")
            data = {
                "type": "minecraft:crafting_shapeless",
                "ingredients": [{"item": full_id(i)} for i in p.ingredients],
                "result": {"item": full_id(p.result), "count": p.count},
            }
        else:
            if not p.ingredient or p.count != 1:
                raise OperatorError("processing recipes need one ingredient and produce one item")
            data = {
                "type": f"minecraft:{p.type}",
                "ingredient": {"item": full_id(p.ingredient)},
                "result": full_id(p.result),
                "experience": 0.1,
                "cookingtime": 200 if p.type == "smelting" else 100,
            }
        pack.set_recipe(target, data)


# ---------------------------------------------------------------------------- loot


class Count(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min: int = Field(ge=0, le=64)
    max: int = Field(ge=0, le=64)


DropCount = Annotated[int, Field(ge=0, le=64)] | Count
"""A fixed drop count (0-64) or a uniform range."""


def _count_provider(count: int | Count) -> Any:
    if isinstance(count, int):
        return count
    if count.min > count.max:
        raise OperatorError("count.min must not exceed count.max")
    if count.min == count.max:
        return count.min
    return {"type": "minecraft:uniform", "min": count.min, "max": count.max}


def _drop_table(table: str, item: str, count: int | Count) -> dict[str, Any]:
    kind = "minecraft:block" if table.startswith("blocks/") else "minecraft:entity"
    entry: dict[str, Any] = {"type": "minecraft:item", "name": full_id(item)}
    provider = _count_provider(count)
    functions: list[dict[str, Any]] = []
    if provider != 1:
        functions.append({"function": "minecraft:set_count", "count": provider})
    if kind == "minecraft:block":
        functions.append({"function": "minecraft:explosion_decay"})
    if functions:
        entry["functions"] = functions
    return {"type": kind, "pools": [{"rolls": 1, "bonus_rolls": 0, "entries": [entry]}]}


class Drop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: str = Field(pattern=ITEM_ID)
    count: DropCount = 1


class LootReplaceParams(_Params):
    item: str | None = Field(default=None, pattern=ITEM_ID, description="the single new drop")
    count: DropCount = 1
    drops: list[Drop] | None = Field(default=None, description="several drops instead of item/count")


@OPERATORS.register("loot_replace")
class LootReplace(Operator):
    name = "loot_replace"
    example = {"op": "loot_replace", "target": "blocks/coal_ore", "params": {"item": "charcoal", "count": {"min": 1, "max": 2}}}
    target_kind = "loot_table"
    summary = "Replace what a block or mob drops with another item and count (or a list of drops)."
    notes = 'Replaces every drop, the Silk Touch branch included. Deepslate ore variants have their own tables; target both when the rule should hold underground (`target: [blocks/iron_ore, blocks/deepslate_iron_ore]`).'
    Params = LootReplaceParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: LootReplaceParams = params  # type: ignore[assignment]
        if (p.item is None) == (p.drops is None):
            raise OperatorError("loot_replace needs either item (with count) or drops")
        drops = p.drops or [Drop(item=p.item, count=p.count)]  # type: ignore[arg-type]
        pack.loot(target)
        tables = [_drop_table(target, _item(d.item), d.count) for d in drops]
        pack.set_loot(target, {"type": tables[0]["type"], "pools": [pool for t in tables for pool in t["pools"]]})

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        return {"item": rng.choice(vocab), "count": rng.choice([1, 1, 2, 3])} if vocab else None


class LootCountParams(_Params):
    count: DropCount


@OPERATORS.register("loot_count")
class LootCount(Operator):
    name = "loot_count"
    example = {"op": "loot_count", "target": "blocks/iron_ore", "params": {"count": 2}}
    target_kind = "loot_table"
    summary = "Change how many of its usual main drop a block or mob gives."
    notes = 'Keeps the usual main drop and changes how many. 0 or a range starting at 0 makes the resource scarce; check that the task stays solvable within its budget.'
    Params = LootCountParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        from mirrorcraft.rules.loot import LootEvaluator

        p: LootCountParams = params  # type: ignore[assignment]
        drops = LootEvaluator(pack.view).evaluate(target)
        if not drops:
            raise OperatorError(f"{target} drops nothing to recount")
        main = max(drops.items(), key=lambda kv: (kv[1], kv[0]))[0]
        pack.loot(target)
        pack.set_loot(target, _drop_table(target, main, p.count))

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        return {"count": rng.choice([0, 2, 3, {"min": 0, "max": 1}, {"min": 2, "max": 4}])}


class LootExtraParams(_Params):
    item: str = Field(pattern=ITEM_ID)
    count: DropCount = 1
    chance: float = Field(default=1.0, gt=0, le=1)


@OPERATORS.register("loot_extra")
class LootExtra(Operator):
    name = "loot_extra"
    example = {"op": "loot_extra", "target": "entities/cow", "params": {"item": "bone", "count": 1, "chance": 0.5}}
    target_kind = "loot_table"
    summary = "Add a coproduct: a block or mob also drops an extra item (optionally with a chance)."
    notes = 'Adds an independent pool (a coproduct) with an optional chance. Observable and rarely route-breaking; a good way to move where task inputs come from.'
    Params = LootExtraParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: LootExtraParams = params  # type: ignore[assignment]
        table = pack.loot(target)
        entry: dict[str, Any] = {"type": "minecraft:item", "name": full_id(_item(p.item))}
        provider = _count_provider(p.count)
        if provider != 1:
            entry["functions"] = [{"function": "minecraft:set_count", "count": provider}]
        pool: dict[str, Any] = {"rolls": 1, "bonus_rolls": 0, "entries": [entry]}
        if p.chance < 1:
            pool["conditions"] = [{"condition": "minecraft:random_chance", "chance": p.chance}]
        table.setdefault("pools", []).append(pool)

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        return {"item": rng.choice(vocab), "count": 1, "chance": rng.choice([1.0, 0.5])} if vocab else None


# ---------------------------------------------------------------------------- tool tiers

TIER_TAGS = {"stone": "needs_stone_tool", "iron": "needs_iron_tool", "diamond": "needs_diamond_tool"}


class ToolTierParams(_Params):
    tier: Literal["wooden", "stone", "iron", "diamond"]


@OPERATORS.register("tool_tier")
class ToolTier(Operator):
    name = "tool_tier"
    example = {"op": "tool_tier", "target": "iron_ore", "params": {"tier": "iron"}}
    target_kind = "block"
    summary = "Change the lowest tool tier that harvests a block with drops (wooden/stone/iron/diamond)."
    notes = 'Rewrites the needs_*_tool block tags. Only raising the tier is observable. Whether a block needs a tool at all is hard-coded and cannot change; raising iron ore to the iron tier is a dead end unless iron comes from elsewhere (for example deepslate iron ore kept at the stone tier).'
    Params = ToolTierParams

    def apply(self, pack: PackBuilder, target: str, params: BaseModel) -> None:
        p: ToolTierParams = params  # type: ignore[assignment]
        block = full_id(target)
        for tier, tag in TIER_TAGS.items():
            values = [v for v in pack.tag_values("blocks", tag) if v != block]
            if tier == p.tier:
                values.append(block)
            pack.set_tag("blocks", tag, values)

    def sample(self, rng: random.Random, view: DataView, target: str, vocab: list[str]) -> dict[str, Any] | None:
        if not view.vanilla.block_info.get(target, {}).get("requires_tool"):
            return None
        current = "wooden"
        for tier, tag in TIER_TAGS.items():
            try:
                if target in view.tag("blocks", tag):
                    current = tier
            except KeyError:
                pass
        order = ("wooden", "stone", "iron", "diamond")
        higher = order[order.index(current) + 1:]  # lowering a tier is not observable
        return {"tier": rng.choice(higher)} if higher else None


def get_operator(name: str) -> Operator:
    cls = OPERATORS.get(name)
    return cls() if isinstance(cls, type) else cls
