# AGENTS.md: working on MirrorCraft

This file is for coding agents (Claude Code, Codex, Cursor, anything else) asked to change
this repository. Codex reads `AGENTS.md` on its own; `CLAUDE.md` imports it for Claude Code.
Read it before touching code. It is kept short on purpose: it says what the
project is, where each concern lives, which rules you must not break, and how to check your
work.

## What this repository is

MirrorCraft builds **paired Minecraft benchmarks**. For each Vanilla world there is a Mirror
world that differs only by one rule datapack. An agent (a Mineflayer "body") plays both; the
server's own advancement system scores it. The paper's method has two halves that the code
mirrors:

1. **Construction** (Appendix F): a designer writes a *rule manifest*, which compiles to a
   datapack and passes static analysis before it is accepted.
2. **Validation** (Section 3.7): every accepted pack is then checked on a real server, in
   pairs, through the same body.

Everything the paper fixes (world count, suites, tasks, budgets) is configuration and lives in
`presets/paper/`. Do not hard-code it.

## First run

```bash
python -m venv .venv && .venv/Scripts/activate   # Windows; bin/activate elsewhere
pip install -e ".[dev]"
cd env && npm install && cd ..
mirrorcraft doctor            # Java, Node, env package, server jar
mirrorcraft rules vanilla     # one-time: extract 1.19 recipes, loot, tags, advancements
pytest                        # offline tests; add --basetemp=.pytest_tmp on Windows if the temp dir is denied
```

The vanilla data cache is required for rule work and for most `tests/test_rules_real.py`
tests. Without it those tests skip; that is expected, not a failure.

## Where things live

| Concern | Path |
| --- | --- |
| Config schema (pydantic; layered defaults < files < env < `--set`) | `src/mirrorcraft/core/config.py` |
| Plugin registries (`@OPERATORS.register`, `@DESIGNERS.register`, `@PROVIDERS.register`) | `src/mirrorcraft/core/registry.py` |
| Deterministic pack zips, hashing, lockfiles, episode records | `src/mirrorcraft/core/packing.py`, `hashing.py`, `lockfile.py`, `records.py` |
| Minecraft server lifecycle, RCON, jar management, world controls | `src/mirrorcraft/server/` |
| Vanilla data extraction (from the server jar) | `src/mirrorcraft/rules/vanilla.py` |
| Read-only view of vanilla data + a compiled pack | `src/mirrorcraft/rules/view.py` |
| Loot table evaluation and item-count bounds | `src/mirrorcraft/rules/loot.py` |
| Which recipe 1.19 applies to a grid or furnace slot | `src/mirrorcraft/rules/crafting.py` |
| Tech graph (transitions between items) for a world profile | `src/mirrorcraft/rules/graph.py` |
| Rule manifest schema, compilation to datapack, `pack.zip` | `src/mirrorcraft/rules/manifest.py` |
| Rule operators (the 11 edits a manifest can express) | `src/mirrorcraft/rules/operators.py` |
| Static analyzer: relevant / observable / encounterable / route-preserving | `src/mirrorcraft/rules/analyze.py` |
| Editable target catalog for a task set | `src/mirrorcraft/rules/catalog.py` |
| Designers (random sampler, LLM Designer/Judge loop) | `src/mirrorcraft/design/` |
| Suite layout, `index.json`, `suite.lock.json` | `src/mirrorcraft/design/suite.py` |
| Mineflayer body client (Python side) and skills | `src/mirrorcraft/env/`, `env/src/` |
| Skill signatures + statuses (single source of truth) | `env/src/skills/spec.json` |
| On-server validation: probes, routes, judgements | `src/mirrorcraft/validate/` |
| Task specs (milestones, fixed score values, budgets) | `src/mirrorcraft/tasks.py` |
| CLI | `src/mirrorcraft/cli.py` |
| Design notes for humans (not read by code) | `docs/wiki/` |
| Paper preset + the six rule manifests | `presets/paper/` |

## Data flow

```
manifest.yaml ──compile──▶ pack.zip ──analyze──▶ report.json ──accept──▶ suite/
      ▲                         │                                        │
      │                   DataView (vanilla + pack)                     │
      │                         │                                        ▼
   designer ◀── catalog/graph/tasks                    probe + route plan (validate)
                                                                        │
                                                     real server ◀── body ──▶ server results
```

- `DataView` (`rules/view.py`) is the single way code reads game data. Do not read the jar or
  the cache directory directly; open a view, then ask it.
- `compile_manifest` is deterministic: the same manifest must produce byte-identical zips.
  If your change alters zip bytes, the lockfile tests will fail; that is intentional.
- A Mirror's `pack.zip` and `manifest.json` are hashed into `suite.lock.json`. Rewriting a
  Mirror deletes its `validation.json`, and a validation whose pack hash no longer matches is
  reported as `stale`. Keep that behaviour.

## Rules you must not break

1. **Never touch advancements.** They are the success judge; the paper and the code both
   depend on them being identical in Vanilla and Mirror.
2. **The body reports what the server did, never what vanilla would do.** Any skill result is
   measured after a server round trip. Do not add client-side predictions, recipe lookups, or
   "helpful" shortcuts that assume vanilla behaviour.
3. **The agent's player is never an operator** and must not gain access to recipes, loot
   tables, datapacks, rule text, or the Mirror's identity. The client does receive some data
   from the server (for example the recipe list); the body must not pass it on. New skills are
   covered by the isolation checks in `validate/session.py` and `validate/suite.py`; keep them
   passing.
4. **Static analysis over-approximates rather than wrongly rejects.** Reachability asks
   whether a route exists, not whether it fits the budget. Do not loosen or tighten checks to
   make a particular pack pass; change `rules.policy` in config if a check is unwanted.
5. **Two correctness layers stay independent.** Static analysis reads data; server validation
   talks to the game. Do not make one call the other to "agree"; a disagreement is a bug to
   report, not to paper over.
6. **Config over numbers.** Thresholds, radii, budgets and batch sizes are `_Section` fields
   in `core/config.py` with sane defaults. If you need a new tuning knob, add a field; do not
   bury a literal in a loop.
7. **Paper fidelity is documented, not faked.** Where 1.19 cannot express a paper rule (see
   the M01/M03 table in the README), the approximation and its reason live in the manifest
   comment and the README. Do not claim exact parity.

## Extension recipes

- **New rule operator**: subclass `Operator` in `rules/operators.py`. Set `name`,
  `target_kind` (`"recipe"`, `"loot_table"` or `"block"`), `summary`, a `Params` pydantic
  model (derive from `_Params`), optionally `example` and `notes`, and implement
  `apply(self, pack, target, params)`, which edits the working copy of the pack. Implement
  `sample(...)` if the random sampler should be able to use it. Register with
  `@OPERATORS.register("name")`. It must compile to standard datapack JSON (no functions that
  read server state) and produce changes the analyzer can see. `pack_format` is read from the
  jar's data, never hard-coded. Add a test in `tests/test_rules_real.py` (uses extracted data) or a
  synthetic one in `tests/test_design_units.py`.
- **New task**: add `TaskSpec` fields (`goal`, milestone advancement ids in dependency order,
  optional `values`, `budget`) under `tasks:` in a config, or to `BUILTIN_TASKS`. Milestone
  values must increase and end at 100.
- **New skill**: edit `env/src/skills/spec.json` first (name, args, statuses), then implement
  the handler in `env/src/skills/`. Add the Python-side typing in `src/mirrorcraft/env/types.py`
  or `skills.py` if the result shape changes. Run `pytest tests/test_body.py` and the real
  server smoke script.
- **New designer / provider**: `@DESIGNERS.register` in `design/`, `@PROVIDERS.register` in
  `llm.py`; both are looked up by name from config.
- **New validation check**: add it to `judge()` in `validate/suite.py`, with a hard failure
  string and a `warn` when it is advisory. Record it in the report dataclasses so it survives
  into `validation.json`.

## How to verify a change

Run in this order; stop at the first failure and fix it.

```bash
pytest                                   # offline: units, fakes, rule tests against extracted data
cd env && npm test && cd ..              # body skill units (node)
mirrorcraft -c presets/paper/config.yaml suite add presets/paper/rules/M02.yaml   # end-to-end compile
mirrorcraft -c presets/paper/config.yaml suite validate --plan                    # no server needed
```

Real-server checks need Java, a cached jar and the accepted EULA. Ask the user before
accepting the EULA; never write it into a config yourself. When they agree, set it only on
that command:

```bash
MIRRORCRAFT_SERVER_TESTS=1 MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true pytest tests/test_server_integration.py
MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true mirrorcraft -c presets/paper/config.yaml suite validate
```

The full `suite validate` starts one server per Mirror and takes minutes per Mirror. Prefer
`--mirror <id>` and `--no-routes` while iterating; run the full set once before claiming
completion.

On Windows, `pytest` may fail with `PermissionError` on the system temp directory. Use
`--basetemp=.pytest_tmp` inside the repository (and delete it afterwards).

## Style and conventions in this repo

- Python 3.10+, type hints everywhere, pydantic v2 models for anything validated, `from
  __future__ import annotations` at the top of new modules.
- Module docstrings state the *why* and the paper link, not a restatement of names. Keep them
  when you edit a module.
- Errors: raise `MirrorCraftError` subclasses from `core/errors.py` so the CLI can turn them
  into friendly messages; `InfraFault` means "rerun", everything else is an evaluation or
  design outcome.
- CLI: every command lives in `cli.py` under the right group (`server`, `env`, `rules`,
  `suite`, `design`, `config`). Keep `--help` text short and factual.
- Docs: README is for humans; docs/wiki is for people designing rules. If you change a
  behaviour the README describes, update both `README.md` and `README.zh.md` (they are kept
  equivalent).
- Commits: imperative subject, body lists what changed and why; the paper section is worth
  naming when a change follows it.

## Things that are easy to get wrong

- Loot drops are random: a comparison between worlds must ignore drops that may or may not
  appear (the validation code already does this in `validate/outcome.py`). Do not add equality
  checks on raw inventories.
- `deepslate_*` ore variants have their own loot tables and recipes. A rule meant to hold
  underground must target both; a rule that only targets `blocks/iron_ore` is not a bug, but
  check the paper's card before "fixing" it.
- Cooking recipes in 1.19 always produce one item; there is no count field. Rules like "raw
  iron smelts into three nuggets" are not expressible and are approximated (M01, M03).
- The server jar's bundled libraries are cached once (`-DbundlerRepoDir`). Start one server
  before launching many in parallel.
- `runs/` holds generated suites and is not important to the source; do not check its
  contents into a change unless the user asks.