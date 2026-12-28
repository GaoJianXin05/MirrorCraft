# MirrorCraft

Code for **MirrorCraft: Paired Evaluation under Hidden Rule Changes in Minecraft**,
accepted to the Findings track of AAMAS 2027 (Hanoi, Vietnam).
[arXiv:2607.29218](https://arxiv.org/abs/2607.29218)

MirrorCraft evaluates agents on familiar Minecraft progression tasks after selected game
mechanics have been changed without notice. Every Mirror world is a copy of a Vanilla world
that differs only by a rule datapack. Agents act through one shared Mineflayer body in both
worlds, and the server's built-in advancements decide success. The difference between a
Vanilla world and its Mirror copy, the Rule Intervention Effect (RIE), measures what the
hidden change costs an agent.

[中文说明](README.zh.md)

---

## Overview

The three tasks (Iron Armor, Diamond, Enchantment) follow one progression route that any
agent with Minecraft knowledge has seen many times. A rule suite edits the transitions on that
route: a log yields two planks instead of four, diamond ore also drops obsidian, the pickaxe
recipe yields a hoe that must be smelted back into a pickaxe. The route still exists, but its
length or shape has changed, and the agent can learn this only from the outcomes of its own
actions.

The repository covers the two halves of the method.

**Construction** (Section 3.2, Appendix F). A rule suite is written as a manifest, a short list
of operator edits. The manifest compiles deterministically into a Java 1.19 datapack, and a
static program checks that each edit is relevant to a task, encounterable, observable, and
route-preserving. Manifests come from the LLM Designer/Judge loop, a seeded sampler, or by
hand.

**Integrity controls** (Section 3.7). Each accepted pack is loaded into a real server and
checked against a Vanilla server: the pack loads, every changed action behaves as predicted,
unchanged actions behave identically in both worlds, a scripted route completes every task,
and the agent's interface reveals nothing about the rules or the world's identity.

The agent never sees rules. Recipes, loot tables and datapacks are not queryable, the player
is not an operator, and every skill reports the inventory change measured after a server round
trip rather than what vanilla Minecraft would produce.

## Release status

The code is being released in seven steps. Steps 1–4 are complete:

1. configuration, plugin registries, hashing, lockfiles and episode records;
2. headless server management and the shared Mineflayer body with 13 skills;
3. Mirror construction: vanilla data extraction, rule operators, the compiler, the static
   analyzer and the Designer/Judge loop;
4. on-server validation of every pack.

Steps 5–7 (world generation for the ten biome worlds, the agent configurations and episode
runner, and the RIE / behavioural analysis) are in preparation. With the current release one
can build and validate Mirror suites; running the paper's agent evaluation requires the later
steps.

## Installation

Requirements: Python 3.10+, Java 17+, Node.js 18+.

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; bin/activate elsewhere
pip install -e ".[dev]"
cd env && npm install && cd ..
mirrorcraft doctor
```

The Minecraft server is not redistributed. Download it from Mojang (the SHA-1 is verified) and
read the [Minecraft EULA](https://aka.ms/MinecraftEULA) before running a server:

```bash
mirrorcraft server fetch --version 1.19
```

MirrorCraft never accepts the EULA on the user's behalf. Set `minecraft.accept_eula: true` in a
config file, or pass `--set minecraft.accept_eula=true` to a single command.

## Configuration

Settings are layered: built-in defaults, then config files given with `-c` (each may
`extends:` another), then environment variables of the form `MIRRORCRAFT__SECTION__KEY`, then
`--set section.key=value`. Later layers take precedence.

The paper's experimental settings (worlds, rule suites, tasks, budgets, controls, Designer
model) are collected in `presets/paper/config.yaml`; experiments are varied there rather than
in code. API keys are read from the environment variable named by `llm.api_key_env` (a `.env`
file in the working directory is loaded) and are never written to configs or logs.

```bash
mirrorcraft -c presets/paper/config.yaml config show
```

## Servers

```bash
mirrorcraft server up --world path/to/world --datapack packs/m02.zip     # start and keep running
mirrorcraft server exec -- node my_agent.js --host {host} --port {port}  # start, run, stop
mirrorcraft server smoke                                                 # end-to-end self-check
```

Each instance runs on a fresh copy of the world template, so inventory, advancements,
entities, dropped items and block state are reset per episode, as in Section 3.1. Datapacks
are installed before the first start, RCON listens on a free port, and the copy is removed on
shutdown. The server jar's bundled libraries are unpacked once into a shared cache; start a
single server before launching many in parallel.

## The Mineflayer body

All configurations act through the same body (`env/`, Section 3.3), driven from Python over
JSON-RPC. The 13 skills and their result statuses are defined once in
`env/src/skills/spec.json`.

```bash
mirrorcraft env skills
mirrorcraft env options
mirrorcraft env repl                                   # start a server and call skills by hand
mirrorcraft env run examples/scripts/skills_smoke.yaml
```

Results report what the server did. `craft_grid` submits an explicit grid and returns whatever
the server places in the result slot, so a changed recipe yields its new item. Tool
requirements are read from the block tags the server sends at login, so a changed tool tier is
reflected in the body's reports. A dug block counts only after the server's block update
arrives. During a call the body may equip a suitable tool and collect nearby drops, and the movement
skills (`prepare_access`, `ascend`) may dig through terrain; it never creates items or selects
subgoals.

## Rule manifests

```yaml
# presets/paper/rules/M03.yaml (excerpt)
id: M03
selected_tasks: [iron_armor, diamond, enchantment]
changes:
  - op: recipe_output
    target: [oak_planks, birch_planks, spruce_planks, jungle_planks]
    params: {count: 6}
    rationale: A trunk yields six matching planks instead of four.
  - op: loot_replace
    target: [blocks/diamond_ore, blocks/deepslate_diamond_ore]
    params: {drops: [{item: diamond, count: 2}, {item: lapis_lazuli, count: 1}]}
    rationale: Each diamond-ore variant yields two diamonds and one lapis lazuli.
```

Eleven operators are available: `recipe_output`, `recipe_ingredient`, `recipe_exclude`,
`recipe_station`, `recipe_remove`, `recipe_add`, `process_output`, `loot_replace`,
`loot_count`, `loot_extra` and `tool_tier`. In `params`, `{name}` and `{prefix}` expand per
target, so a single rule can map every log to its own planks.

```bash
M="mirrorcraft -c presets/paper/config.yaml"
$M rules vanilla                  # once per version: extract game data from the jar
$M rules ops                      # operators and parameters
$M rules catalog                  # editable targets on the selected tasks' routes
$M rules check my_rules.yaml      # compile and analyze; non-zero exit on a hard failure
$M rules compile my_rules.yaml -o out/
```

The static analyzer builds a transition graph for Vanilla and for the Mirror and checks every
rule for the four properties of Section 3.2: it lies on a route to a selected task, the agent
can still encounter it, repeating the usual action reveals it (or it opens a new route), and
every task remains reachable. A rule that fails any of these is rejected; each requirement can
be relaxed in `rules.policy`. Large changes in route length are reported as warnings for the
Judge unless hard limits are set (`min_route_ratio`, `max_route_ratio`). Packs that touch
advancements are always rejected.

## Rule suites

```bash
$M suite add presets/paper/rules/*.yaml   # the six suites of the paper
$M suite build                            # Designer/Judge loop (Appendix F)
$M suite build --designer sampler         # seeded random suites, no model required
$M suite verify                           # lockfile check, recompilation and re-analysis
```

A suite directory holds `suite.json`, `index.json`, `suite.lock.json` and, per Mirror,
`manifest.json`, `pack.zip`, `report.json`, a human-readable `sheet.md` and, for model-designed
Mirrors, `design_log.json` with every prompt and response.

**Designer and Judge.** With `suite.designer: llm` the loop of Appendix F runs as described:
the Designer starts from a complete sampler specification and returns complete replacement
specifications conditioned on the constraints, the theme, the editable catalog, the static
report and the previous Judge report; an independent Judge screens each statically valid
candidate. A manifest is accepted only when it compiles, has no hard failure, and the Judge
assesses every selected task as solvable. Neither role ever sees agent outcomes. The same loop
can be driven from any chat model or coding agent without an API:

```bash
$M design prompt designer --mirror M07 --theme "Quantity scarcity"
$M rules check round1.json
$M design prompt judge --spec round1.json
$M design accept round1.json --mirror M07 --judge-report judge1.json
```

The Claude Code skill in `.claude/skills/mirrorcraft-designer/` follows this workflow.

## On-server validation

```bash
$M suite validate --plan          # no server: probes, predictions and simulated routes
$M suite validate --mirror M02
$M suite validate                 # every Mirror; one server per Mirror
```

`suite validate` starts a Vanilla server and one server per Mirror and runs the same body in
each. A Mirror fails when its pack does not load cleanly, when a probe result falls outside
the static prediction, when a change the analyzer calls observable produces the same result in
both worlds, when an unchanged control action differs between the worlds, when the scripted
route cannot complete a selected task, or when the isolation checks find any access to rules,
commands or the world's identity. A route longer than the action budget is a warning, since
an intervention may lengthen a route while the budget stays fixed. Drops that may or may not
occur are excluded when the two worlds are compared. Infrastructure faults are rerun.

Reports are written to `mirrors/<id>/validation.json` and recorded in the lockfile;
`index.json` marks each Mirror `pass`, `fail` or `stale`.

Three parts of this release are weaker than the controls described in Section 3.7. Invariance
is checked per control action rather than by comparing serialized observations of a full
action sequence; the interface check compares observation fields rather than values; and
validation runs in a superflat world with resources placed over RCON instead of in the
generated biome worlds. The last point will be resolved with world generation (step 5).

## The paper configuration

`presets/paper/rules/M01.yaml` to `M06.yaml` encode the six rule suites of Figure 5.

| Suite | Route change |
| --- | --- |
| M01 | quantity scarcity |
| M02 | byproduct shortcuts |
| M03 | yield expansion |
| M04 | compressed resource drops |
| M05 | route substitution |
| M06 | byproduct redistribution |

Two rules in Figure 5 change the number of items a furnace recipe yields, which a Java 1.19
datapack cannot express (cooking recipes always produce one item). In this release M01 smelts
raw iron into one nugget instead of three, and M03 omits the rule that raw iron smelts into
two ingots. As a result an M01 ingot costs nine raw iron rather than three, and the scripted
M01 routes exceed the action budgets. Both manifests document the change. Results on M01 and
M03 obtained with this release are therefore not directly comparable with Tables 15 and 17;
M02, M04, M05 and M06 follow Figure 5.

Scores use the milestone values of Section 3.4: Iron Armor 15 / 35 / 65 / 100, Diamond
10 / 25 / 50 / 70 / 100, Enchantment 10 / 25 / 45 / 60 / 75 / 90 / 100. The episode score is
the value of the deepest completed milestone, so a changed route that skips an intermediate
milestone still receives 100.

## Design notes

`docs/wiki/` collects notes for rule designers: the Java 1.19 data formats that rule packs
touch (recipes, loot tables, mining tiers, smelting, enchanting, advancements, world
generation), the design principles and patterns behind the suites, a walkthrough of M01–M06,
and a Chinese–English glossary. The code does not read these files.

## Modifying the code

`AGENTS.md` describes the code structure, the invariants that the evaluation depends on, how
to add operators, tasks, skills and validation checks, and how to test a change. When a coding
agent such as Claude Code or Codex is used to adapt this repository, have it read `AGENTS.md`
before giving it the task.

## Repository layout

```
src/mirrorcraft/
  core/      configuration, registries, hashing, lockfiles, deterministic zips, episode records
  server/    server jar, server.properties, RCON, world controls, instance lifecycle
  env/       Python side of the body: client, result types, step scripts
  rules/     vanilla data, data view, loot and crafting models, transition graph,
             operators, manifests, static analysis
  design/    designers, prompts, suite layout
  validate/  on-server validation: probes, routes, sessions, verdicts
  tasks.py   tasks: milestones, milestone values, budgets
  cli.py     the `mirrorcraft` command
env/         Node package: Mineflayer body and skills over JSON-RPC
docs/wiki/   design notes
presets/     configurations, including the paper's (presets/paper/)
tests/       test suite
```

## Tests

```bash
pytest                    # offline; on Windows add --basetemp=.pytest_tmp if the temp directory is not writable
cd env && npm test
MIRRORCRAFT_SERVER_TESTS=1 MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true pytest tests/test_server_integration.py
```

The last command starts real servers and requires Java, the cached jar and an accepted EULA.

## Citation

```bibtex
@misc{gao2026mirrorcraft,
  title         = {MirrorCraft: Paired Evaluation under Hidden Rule Changes in Minecraft},
  author        = {Gao, Jianxin and Hu, Beini and Li, Runze and Fang, Hongjian and Peng, Wanli},
  year          = {2026},
  eprint        = {2607.29218},
  archivePrefix = {arXiv},
  url           = {https://arxiv.org/abs/2607.29218}
}
```

## License

The code is released under the [MIT License](LICENSE). Minecraft is a trademark of Mojang
Studios; the server jar is downloaded from Mojang and is not part of this repository.
