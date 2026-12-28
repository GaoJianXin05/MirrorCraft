---
name: mirrorcraft-designer
description: Design MirrorCraft Mirror rule datapacks with the paper's Designer/Judge workflow (Appendix F) using the mirrorcraft CLI, the static analyzer and the design notes in docs/wiki. Use when asked to create, revise, judge or batch-generate Mirror rule sets, rule suites or hidden-rule datapacks for a MirrorCraft benchmark.
---

# MirrorCraft Designer/Judge

You build Mirror rule sets: hidden datapack rules that change what some actions in Minecraft
produce. You never write datapack JSON by hand. You write a **rule manifest** (spec), the
compiler turns it into a deterministic datapack, and the static analyzer checks it. An
**independent Judge** audits every statically valid candidate before it is accepted.

All commands take the same config: set it once, for example
`M="mirrorcraft -c presets/paper/config.yaml"` (add `--set suite.id=...` for another suite).
Run them from the repository root with the project's virtual environment active.

## 0. Prepare (once per machine and Minecraft version)

```bash
$M rules vanilla        # extract recipes, loot tables, tags, advancements from the server jar
$M rules ops         # the operators, their parameters and an example each
```

If `rules vanilla` reports a missing server jar, run `$M server fetch` first. Never accept the
Minecraft EULA on the user's behalf.

## 1. Understand the request

Settle with the user, or read from the config (`$M config show`):

- suite id, number of Mirrors, Mirror ids (`suite.id_format`);
- selected tasks (`suite.tasks`) and the number of changes (`suite.min_changes`..`max_changes`);
- constraints and per-Mirror themes (`suite.constraints`, `suite.themes`);
- what already exists: `$M suite index`, then read `runs/suites/<suite>/index.json` and the
  `sheet.md` of existing Mirrors so you do not repeat them.

## 2. Design one Mirror (the Designer role)

1. Get the complete Designer brief. It holds the paper's Designer contract, the operators,
   the catalog of editable targets with the tasks' dependency routes, and the suite's
   existing Mirrors:

   ```bash
   $M design prompt designer --mirror M07 --theme "Quantity scarcity: ..."
   ```

2. Look things up when unsure: `$M rules catalog` lists every editable recipe and drop on the
   tasks' routes, from the extracted game data. The wiki (`docs/wiki/`) explains 1.19
   mechanics and what a data pack cannot express (for example, cooking recipes always yield
   one item). Facts about specific recipes and drops come from the data, never from memory.
3. Write the Designer response (one JSON object with `design_summary`, `resolved_feedback`
   and a complete `spec`) to `runs/design/<suite>/<mirror>/round1.json`.
4. Check it: `$M rules check runs/design/<suite>/<mirror>/round1.json`. The static report is
   authoritative. Fix **every** hard failure and write `round2.json`, and so on, for at most
   `suite.max_rounds` rounds. To see the report the way the Designer prompt shows it:
   `$M design prompt designer --mirror M07 --spec round2.json --no-system`.

Design guidance (more in `docs/wiki/mirrorcraft/design-patterns.md`):

- every rule must be observable when the agent repeats its usual action, encounterable
  while pursuing a selected task, and relevant to a Vanilla or Mirror route;
- every selected task must stay solvable; prefer two to six interpretable rules;
- one rule can cover several targets (`target: [...]`, with `{prefix}`/`{name}` placeholders
  in params, e.g. matching planks for every log);
- shortcuts and heavy scarcity are flagged as warnings; keep them only when the theme or
  the user explicitly asks for them.

## 3. Judge it (the Judge role, independently)

The Designer must not judge its own spec. Get the Judge brief:

```bash
$M design prompt judge --spec runs/design/<suite>/<mirror>/round2.json --theme "..."
```

Give the whole output to a **fresh subagent** (no design history) and ask it to return only
the Judge JSON object. Save that as `judge2.json` next to the round.

- `accept` with no hard failures and every selected task assessed `"solvable": true`:
  go to step 4.
- `revise`: write the next round from the revision instructions, check it statically, judge again:
  `$M design prompt designer --mirror M07 --spec round2.json --judge-report judge2.json`.
- `reject`: start a new design for the same Mirror id.

## 4. Accept and freeze

```bash
$M design accept runs/design/<suite>/<mirror>/round2.json --mirror M07 \
   --judge-report runs/design/<suite>/<mirror>/judge2.json --designer-name claude-code
$M suite verify
```

`design accept` re-runs the static checks, refuses duplicates of existing Mirrors, writes
`manifest.json`, `pack.zip`, `report.json` and `sheet.md`, and refreshes the index and
lockfile. `suite verify` re-checks every pack against its lockfile and a fresh compile.

Then check the new Mirror on a real server:

```bash
$M suite validate --plan --mirror M07     # no server: probes, predictions, simulated routes
$M suite validate --mirror M07            # needs the user's EULA acceptance (see below)
```

`--plan` shows what each changed action should do in both worlds and how many actions each
task's scripted route takes; a route over the task's budget deserves a second look. The real
run needs `minecraft.accept_eula`: ask the user, and pass it only for that command
(`MIRRORCRAFT__MINECRAFT__ACCEPT_EULA=true`), never in a config file. A failed validation
means the pack, the analyzer or the body disagrees with the server; report the
`hard_failures` from `mirrors/<id>/validation.json` rather than retrying until it passes.

Hand-written manifests that need no Judge (for example the paper's Figure 5 suites) are
added with `$M suite add presets/paper/rules/*.yaml`. Fully automatic batches with an API
model use `$M suite build` (designer `llm`) or `--designer sampler` (no model).

## Rules

- Change rules only through manifests and the listed operators. Never edit advancements:
  they are the success judge.
- Keep the Designer's and the Judge's outputs as files; they are the audit trail.
- Do not look at agent evaluation results when designing or judging; suites are frozen
  before evaluation.
- Report to the user what was accepted (ids, rule summaries, warnings) and what failed.
