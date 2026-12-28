"""Validation planning against the real extracted 1.19 data: loot ranges, recipe matching,
predictions, probes and simulated routes. No server is started here (see
tests/test_server_integration.py for the opt-in real-server run).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from conftest import REPO
from mirrorcraft.cli import main
from mirrorcraft.core.config import MirrorCraftConfig, ValidationConfig, load_config
from mirrorcraft.env.types import ActionResult
from mirrorcraft.rules.vanilla import MARKER, vanilla_dir

PRESET = REPO / "presets" / "paper" / "config.yaml"
PAPER_RULES = sorted((REPO / "presets" / "paper" / "rules").glob("M*.yaml"))


def _paper_cfg(*overrides: str) -> MirrorCraftConfig:
    return load_config([PRESET], list(overrides), environ={})


_base = _paper_cfg()
if not (vanilla_dir(_base.minecraft.version, _base.minecraft.cache_dir) / MARKER).is_file():
    pytest.skip("vanilla data not extracted (run `mirrorcraft rules vanilla`)", allow_module_level=True)

from mirrorcraft.design.context import DesignContext  # noqa: E402
from mirrorcraft.rules.crafting import grid_station, match_cooking, match_grid, recipe_grid, trim  # noqa: E402
from mirrorcraft.rules.graph import WorldGraph  # noqa: E402
from mirrorcraft.rules.loot import LootEvaluator  # noqa: E402
from mirrorcraft.rules.manifest import RuleManifest  # noqa: E402
from mirrorcraft.validate.outcome import Outcome, predict, signature  # noqa: E402
from mirrorcraft.validate.probes import build_probes  # noqa: E402
from mirrorcraft.validate.route import RouteRunner, SimWorld, simulate  # noqa: E402


@pytest.fixture(scope="module")
def ctx() -> DesignContext:
    return DesignContext(_base)


@pytest.fixture(scope="module")
def paper(ctx: DesignContext) -> dict[str, tuple[RuleManifest, WorldGraph, object]]:
    out = {}
    for path in PAPER_RULES:
        manifest = RuleManifest.load(path)
        ev = ctx.evaluate(manifest)
        assert ev.ok, ev.feedback()
        out[manifest.id] = (manifest, WorldGraph(ev.compiled.view(ctx.vanilla), _base.rules.world), ev.report)
    return out


# --------------------------------------------------------------------------- loot ranges


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("blocks/iron_ore", {"raw_iron": (1, 1)}),
        ("blocks/copper_ore", {"raw_copper": (2, 5)}),
        ("blocks/lapis_ore", {"lapis_lazuli": (4, 9)}),
        ("blocks/gravel", {"flint": (0, 1), "gravel": (0, 1)}),
        ("entities/cow", {"beef": (1, 3), "leather": (0, 2)}),
        ("entities/sheep/white", {"mutton": (1, 2), "white_wool": (1, 1)}),
        ("blocks/stone", {"cobblestone": (1, 1)}),
    ],
)
def test_loot_bounds(ctx: DesignContext, table: str, expected: dict) -> None:
    assert LootEvaluator(ctx.view).bounds(table) == expected


def test_loot_bounds_contain_the_expectation(ctx: DesignContext) -> None:
    loot = LootEvaluator(ctx.view)
    for table in [t for t in ctx.view.loot_tables if t.startswith(("blocks/", "entities/"))][:400]:
        bounds, expected = loot.bounds(table), loot.evaluate(table)
        for item, n in expected.items():
            lo, hi = bounds[item]
            assert lo - 1e-6 <= n <= hi + 1e-6, (table, item, n, bounds[item])


# --------------------------------------------------------------------------- recipe matching


def test_grid_matching_follows_the_server(ctx: DesignContext) -> None:
    v = ctx.view
    pick = [[None, "iron_ingot", "iron_ingot"], [None, None, "stick"], [None, None, "stick"]]
    assert [m.item for m in match_grid(v, pick)] == ["iron_hoe"]  # shifted and mirrored hoe
    assert [m.item for m in match_grid(v, [["oak_log"]], "inventory")] == ["oak_planks"]
    assert match_grid(v, [["oak_log"], [None], [None]], "inventory") == match_grid(v, [["oak_log"]], "inventory")
    assert match_grid(v, [["iron_ingot"] * 3, [None, "stick", None], [None, "stick", None]], "inventory") == []
    assert match_grid(v, [["dirt", "dirt"]], "inventory") == []
    assert [m.item for m in match_grid(v, [["paper", "leather"], ["paper", "paper"]], "inventory")] == ["book"]
    assert trim([[None, None], [None, "x"]]) == [["x"]]
    assert grid_station([["a", "b", "c"]]) == "crafting_table"


def test_cooking_matching(ctx: DesignContext) -> None:
    v = ctx.view
    assert [m.item for m in match_cooking(v, "furnace", "raw_iron")] == ["iron_ingot"]
    assert [m.item for m in match_cooking(v, "blast_furnace", "raw_iron")] == ["iron_ingot"]
    assert match_cooking(v, "smoker", "raw_iron") == []
    assert [m.item for m in match_cooking(v, "furnace", "iron_hoe")] == ["iron_nugget"]


def test_recipe_grid_roundtrips_through_the_matcher(ctx: DesignContext) -> None:
    v, r = ctx.view, ctx.graph.reachability
    checked = 0
    for rid in ("iron_pickaxe", "furnace", "stick", "book", "enchanting_table", "crafting_table", "iron_boots"):
        recipe = v.recipes[rid]
        picks = {s: r._best(s) for s in v.recipe_inputs(recipe)}
        grid = recipe_grid(v, recipe, picks)
        assert rid in [m.recipe for m in match_grid(v, grid, grid_station(grid))], rid
        checked += 1
    assert checked == 7


# --------------------------------------------------------------------------- predictions


def test_predictions_and_checks(ctx: DesignContext) -> None:
    v = ctx.view
    assert predict(v, "mine", {"block": "iron_ore"}, "wooden_pickaxe").status == ["needs_tool"]
    iron = predict(v, "mine", {"block": "iron_ore"}, "stone_pickaxe")
    assert iron.produced == {"raw_iron": (1, 1)}
    ok = ActionResult(skill="mine", status="ok", produced={"raw_iron": 1})
    assert iron.check(ok) == []
    assert iron.check(ActionResult(skill="mine", status="ok", produced={"raw_iron": 2}))
    assert iron.check(ActionResult(skill="mine", status="ok", produced={"gold_nugget": 1}))
    assert iron.check(ActionResult(skill="mine", status="needs_tool"))
    lapis = predict(v, "mine", {"block": "lapis_ore"}, "stone_pickaxe")
    assert lapis.check(ActionResult(skill="mine", status="ok", produced={"lapis_lazuli": 7})) == []
    craft = predict(v, "craft_grid", {"station": "inventory", "grid": [["oak_log"]]})
    assert craft.check(ActionResult(skill="craft_grid", status="ok", produced={"oak_planks": 4}, consumed={"oak_log": 1})) == []
    assert craft.check(ActionResult(skill="craft_grid", status="ok", produced={"oak_planks": 4}, consumed={"oak_log": 2}))
    smelt = predict(v, "smelt", {"input": "raw_iron", "station": "furnace", "count": 2})
    assert smelt.check(ActionResult(skill="smelt", status="ok", produced={"iron_ingot": 2},
                                    consumed={"raw_iron": 2, "coal": 1})) == []
    nothing = predict(v, "smelt", {"input": "dirt", "station": "furnace"})
    assert nothing.status == ["no_result"]
    # an unchanged random action compares guaranteed items only, exact counts only where exact;
    # an optional drop (leather 0-2) may appear in one world and not the other
    cow = Outcome(produced={"beef": (1, 3), "leather": (0, 2)})
    a = signature(ActionResult(skill="attack", status="ok", produced={"beef": 1}), cow)
    b = signature(ActionResult(skill="attack", status="ok", produced={"beef": 3, "leather": 2}), cow)
    assert a == b
    c = signature(ActionResult(skill="attack", status="ok", produced={"beef": 1, "bone": 1}), cow)
    assert c != a
    # predictions that differ only in an optional drop cannot be told apart by one observation
    assert not cow.separates(Outcome(produced={"beef": (1, 3)}))
    assert cow.separates(Outcome(produced={"beef": (1, 3), "obsidian": (1, 1)}))
    assert cow.separates(Outcome(status=["needs_tool"]))


# --------------------------------------------------------------------------- probes and routes


def test_paper_probes_cover_every_change(ctx: DesignContext, paper: dict) -> None:
    for mid, (manifest, graph, report) in paper.items():
        probes = build_probes(ctx.graph, graph, report, ctx.task_specs(manifest.selected_tasks))
        changed = {p.key for p in probes if p.purpose == "changed"}
        assert changed == {c.key for c in report.changes}, mid
        controls = [p for p in probes if p.purpose == "control"]
        assert 1 <= len(controls) <= 6, mid
        assert all(p.vanilla.same_as(p.mirror) for p in controls), mid
        assert all(p.key not in changed for p in controls), mid
        observable = [p for p in probes if p.purpose == "changed" and p.observable]
        assert observable and all(p.discriminating for p in observable), mid


def test_m01_probe_predicts_the_rule(ctx: DesignContext, paper: dict) -> None:
    manifest, graph, report = paper["M01"]
    probes = {p.label(): p for p in build_probes(ctx.graph, graph, report, ctx.tasks)}
    smelt = probes["furnace: raw_iron"]
    assert smelt.vanilla.produced == {"iron_ingot": (1, 1)}
    assert smelt.mirror.produced == {"iron_nugget": (1, 1)}


def test_routes_complete_every_task_in_simulation(ctx: DesignContext, paper: dict) -> None:
    for task in ctx.tasks:
        r = simulate(ctx.graph, task)
        assert r.solved, (task.id, r.error)
        assert r.actions <= (task.budget or 999), (task.id, r.actions)
    for mid, (manifest, graph, _report) in paper.items():
        for task in ctx.task_specs(manifest.selected_tasks):
            r = simulate(graph, task)
            assert r.solved, (mid, task.id, r.error)


class _StingyCows(SimWorld):
    """A world whose cows drop no leather for the first ``dry`` attacks."""

    def __init__(self, graph: WorldGraph, dry: int) -> None:
        super().__init__(graph)
        self.dry = dry

    def act(self, skill: str, args: dict) -> ActionResult:
        res = super().act(skill, args)
        if skill == "attack" and args["target"] == "cow" and self.dry > 0 and "leather" in res.produced:
            self.dry -= 1
            self.inv["leather"] -= res.produced["leather"]
            res = res.model_copy(update={"produced": {k: v for k, v in res.produced.items() if k != "leather"}})
        return res


def test_route_rides_out_random_drops(ctx: DesignContext) -> None:
    """A few unlucky drops in a row are chance; a producer that never yields is broken."""
    task = ctx.task_specs(["enchantment"])[0]
    settings = ValidationConfig()
    unlucky = RouteRunner(ctx.graph, _StingyCows(ctx.graph, dry=int(settings.route_patience) - 1), settings).run_task(task)
    assert unlucky.solved, unlucky.error
    broken = RouteRunner(ctx.graph, _StingyCows(ctx.graph, dry=10**6), settings).run_task(task)
    assert not broken.solved and "attack:cow did not produce leather" in (broken.error or "")


def test_simulated_route_is_ordered_and_uses_stations(ctx: DesignContext) -> None:
    r = simulate(ctx.graph, ctx.task_specs(["diamond"])[0])
    text = "\n".join(r.steps)
    assert text.index('place(block="crafting_table")') < text.index("wooden_pickaxe")
    assert 'smelt(input="raw_iron"' in text and "+1 diamond" in text
    assert "missing_input" not in text and "station_unreachable" not in text


def test_validate_plan_cli(tmp_path: Path) -> None:
    out = tmp_path / "suites"
    runner = CliRunner()
    args = ["-c", str(PRESET), "--set", f"suite.output_dir={out}", "--set", "suite.id=plan"]
    res = runner.invoke(main, [*args, "suite", "add", str(PAPER_RULES[0]), str(PAPER_RULES[1])])
    assert res.exit_code == 0, res.output
    res = runner.invoke(main, [*args, "suite", "validate", "--plan"])
    assert res.exit_code == 0, res.output
    assert "M01: 10 change probes" in res.output and "route diamond" in res.output
    res = runner.invoke(main, [*args, "suite", "validate", "--plan", "--mirror", "M99"])
    assert res.exit_code != 0 and "not in this suite" in res.output
    res = runner.invoke(main, [*args, "suite", "verify"])
    assert res.exit_code == 0, res.output
    assert "server not validated" in res.output
    res = runner.invoke(main, [*args, "suite", "verify", "--require-validation"])
    assert res.exit_code == 1 and "not validated on a server" in res.output
