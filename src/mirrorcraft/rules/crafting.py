"""Which recipe the server applies to a concrete input: a crafting grid or a furnace slot.

The tech graph reasons about recipes by id; an agent only submits items. These functions
answer the agent-side question ("what does this grid make here?") the way 1.19 matches
recipes, so a probe can predict the server's answer in a Vanilla and a Mirror world:

- shaped recipes: the pattern (shrunk to its used rows/columns) at any offset of the grid,
  also mirrored left-right; cells outside it must be empty;
- shapeless recipes: a one-to-one assignment of the grid's items to the ingredients;
- cooking recipes: the station's recipe type whose single ingredient accepts the item.

Several matching recipes with different results make the outcome ambiguous: the server picks
one by its internal map order, which static analysis cannot know.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from mirrorcraft.rules.view import DataView, short_id

Grid = list[list[str | None]]

COOKING_TYPE = {"furnace": "smelting", "blast_furnace": "blasting", "smoker": "smoking"}
GRID_SIZE = {"inventory": 2, "crafting_table": 3}


@dataclass(frozen=True)
class Match:
    recipe: str
    item: str
    count: int


def _norm(cell: Any) -> str | None:
    if cell is None:
        return None
    text = str(cell).strip()
    return short_id(text) if text and text not in {"air", "minecraft:air", "null"} else None


def trim(grid: Grid) -> Grid:
    """Drop empty border rows and columns (the server's own normalisation)."""
    rows = [[_norm(c) for c in row] for row in grid]
    width = max((len(r) for r in rows), default=0)
    rows = [r + [None] * (width - len(r)) for r in rows]
    used_rows = [i for i, r in enumerate(rows) if any(c is not None for c in r)]
    used_cols = [j for j in range(width) if any(r[j] is not None for r in rows)]
    if not used_rows:
        return []
    return [row[used_cols[0] : used_cols[-1] + 1] for row in rows[used_rows[0] : used_rows[-1] + 1]]


def _shaped_cells(view: DataView, recipe: dict[str, Any]) -> list[list[frozenset[str] | None]]:
    key = {k: view.ingredient_options(v) for k, v in recipe.get("key", {}).items()}
    pattern = [str(r) for r in recipe.get("pattern", [])]
    width = max((len(r) for r in pattern), default=0)
    cells = [[key.get(c, frozenset()) if c != " " else None for c in row.ljust(width)] for row in pattern]
    used_rows = [i for i, r in enumerate(cells) if any(c is not None for c in r)]
    used_cols = [j for j in range(width) if any(r[j] is not None for r in cells)]
    if not used_rows:
        return []
    return [row[used_cols[0] : used_cols[-1] + 1] for row in cells[used_rows[0] : used_rows[-1] + 1]]


def _shaped_matches(cells: list[list[frozenset[str] | None]], grid: Grid) -> bool:
    if len(cells) != len(grid) or (cells and len(cells[0]) != len(grid[0])):
        return False
    for flip in (False, True):
        ok = True
        for row_c, row_g in zip(cells, grid):
            pattern_row = list(reversed(row_c)) if flip else row_c
            for want, got in zip(pattern_row, row_g):
                if (want is None) != (got is None) or (want is not None and got not in want):
                    ok = False
                    break
            if not ok:
                break
        if ok:
            return True
    return False


def _assign(slots: list[frozenset[str]], items: list[str]) -> bool:
    """Perfect matching of items to ingredient slots (small: at most nine of each)."""
    if len(slots) != len(items):
        return False

    def go(i: int, used: frozenset[int]) -> bool:
        if i == len(items):
            return True
        return any(j not in used and items[i] in slots[j] and go(i + 1, used | {j}) for j in range(len(slots)))

    return go(0, frozenset())


def grid_size(grid: Grid) -> tuple[int, int]:
    t = trim(grid)
    return (len(t[0]) if t else 0, len(t))


@dataclass(frozen=True)
class _Compiled:
    shaped: list[tuple[str, list[list[frozenset[str] | None]], Match]]
    shapeless: list[tuple[str, list[frozenset[str]], Match]]
    cooking: dict[str, list[tuple[frozenset[str], Match]]]


def _index(view: DataView) -> _Compiled:
    """Recipes with their ingredients resolved once per view (tags are expensive)."""
    cached = view.__dict__.get("_recipe_index")
    if cached is not None:
        return cached
    shaped, shapeless, cooking = [], [], {k: [] for k in COOKING_TYPE.values()}
    for rid, recipe in sorted(view.recipes.items()):
        result = view.recipe_result(recipe)
        if result is None:
            continue
        m = Match(rid, result[0], result[1])
        kind = view.recipe_type(recipe)
        if kind == "crafting_shaped":
            shaped.append((rid, _shaped_cells(view, recipe), m))
        elif kind == "crafting_shapeless":
            shapeless.append((rid, [view.ingredient_options(i) for i in recipe.get("ingredients", [])], m))
        elif kind in cooking:
            cooking[kind].append((view.ingredient_options(recipe.get("ingredient")), m))
    index = _Compiled(shaped, shapeless, cooking)
    view.__dict__["_recipe_index"] = index
    return index


def match_grid(view: DataView, grid: Grid, station: str = "crafting_table") -> list[Match]:
    """Every crafting recipe of ``view`` that accepts this grid (usually zero or one)."""
    g = trim(grid)
    if not g:
        return []
    limit = GRID_SIZE.get(station, 3)
    if len(g) > limit or len(g[0]) > limit:
        return []
    items = [c for row in g for c in row if c is not None]
    index = _index(view)
    out = [m for _, cells, m in index.shaped if _shaped_matches(cells, g)]
    out += [m for _, slots, m in index.shapeless if len(slots) == len(items) and _assign(slots, items)]
    return sorted(out, key=lambda m: m.recipe)


def match_cooking(view: DataView, station: str, item: str) -> list[Match]:
    """Cooking recipes of the station's type whose ingredient accepts ``item``."""
    kind = COOKING_TYPE.get(station)
    if kind is None:
        return []
    return [m for options, m in _index(view).cooking[kind] if short_id(item) in options]


def recipe_grid(view: DataView, recipe: dict[str, Any], pick: dict[frozenset[str], str]) -> Grid:
    """A grid that submits ``recipe`` with one chosen item per ingredient (``pick`` maps an
    ingredient's options to the item to use). Shapeless ingredients fill rows of the smallest
    square grid that holds them."""
    kind = view.recipe_type(recipe)
    if kind == "crafting_shaped":
        return [[pick[c] if c is not None else None for c in row] for row in _shaped_cells(view, recipe)]
    ings = [pick[view.ingredient_options(i)] for i in recipe.get("ingredients", [])]
    side = 2 if len(ings) <= 4 else 3
    rows: Grid = []
    for i in range(0, len(ings), side):
        chunk: list[str | None] = list(ings[i : i + side])
        rows.append(chunk + [None] * (side - len(chunk)))
    return rows


def grid_station(grid: Grid) -> str:
    w, h = grid_size(grid)
    return "inventory" if w <= 2 and h <= 2 else "crafting_table"


def grid_items(grid: Grid) -> dict[str, int]:
    return dict(Counter(c for row in trim(grid) for c in row if c is not None))
