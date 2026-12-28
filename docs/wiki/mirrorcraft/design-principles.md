---
title: Mirror design principles
tags: [design, principles, judge, acceptance, observable, relevant, encounterable, solvable]
applies_to: MirrorCraft rule manifests (kind=mirror)
sources:
  - MirrorCraft paper, Sections 3, 3.7 and F.3 (arXiv:2607.29218)
---

# What a Mirror is

A Mirror world is a copy of a Vanilla world whose game rules were changed by a data pack the
agent never sees. The agent plays the same task in both worlds. The paired difference in
outcomes measures what the hidden change costs it.

Identical in both worlds:
- the task, the start state and the world;
- the success judge, the server's own advancements.

Only recipes, loot tables and tags differ. In a Mirror episode with hidden rules, the agent
gets no rule description and cannot query the server's rules. It can only notice a change from
the outcome of an affected action.

# What every rule needs

The static analyzer checks these per rule (one manifest change, which may cover several
targets):

1. **Relevant.** The rule changes an action on a Vanilla or Mirror route of a selected task.
   A change nobody meets while doing the task tests nothing.
2. **Encounterable.** An agent pursuing the task can actually meet the rule in the Mirror. A
   rule whose inputs became unobtainable, or that is shadowed by another rule, never fires.
3. **Observable or enabling.** Repeating the usual Vanilla action gives a visibly different
   outcome:
   - a different item;
   - a different count;
   - nothing at all;
   - a station that will not start;
   - a pickaxe that no longer works.

   A rule that only *adds* an option (a new recipe, a looser tool tier) is invisible to an
   agent that keeps doing what it knows. Such a rule is acceptable only as the enabling half of
   a pair whose other half breaks the usual route.

For the whole Mirror:

4. **Solvable.** Every selected task stays reachable within its action budget. A detour is
   fine; a dead end is not.
5. **Bounded.** The number of effectively changed rules stays within the suite's limits
   (`suite.min_changes`..`max_changes`; the paper prefers two to six).

The analyzer flags routes much shorter or longer than Vanilla as warnings
(`rules.policy.warn_route_ratio`). Shortcuts and heavy scarcity are revision reasons for the
Judge unless the suite explicitly asks for them, as the paper's M02 and M03 do.

# Interpretability

A good Mirror reads like a consistent alternative physics, not noise:

- prefer replacements within an item family (ingots for ingots, logs for planks), or swaps
  of two related items;
- give every rule a one-sentence rationale an attentive player could have written after
  noticing it;
- make the alternative discoverable from what the agent sees. If smelting raw iron stops
  giving iron, iron should come from something the agent already handles, not from an
  unrelated item it has no reason to try;
- do not stack many tiny changes that interact in ways no player could untangle within the
  action budget.

# Acceptance (paper Appendix F.1)

A candidate is finalized only when all three hold:

1. it compiles;
2. the Judge reports no hard failure;
3. the Judge assesses every selected task as solvable.

The Judge audits observability, coherence, interactions between rules, and task
feasibility. Static-only runs end after the compiler audit. Suites are frozen before any agent
is evaluated, and evaluation results are never used to select or revise them.

# Admission on the server (paper Section 3.7)

Acceptance is a judgement on paper; admission checks the server agrees. `mirrorcraft suite
validate` loads each pack into a real server and plays the same scripted actions in Vanilla and
in the Mirror:

- the pack loads: right game version, pack enabled, every pack recipe known to the server,
  no new startup errors;
- every changed action gives the outcome the analyzer predicted, in both worlds, and a change
  called observable really looks different;
- untouched actions on the Vanilla routes give the same result in both worlds;
- a scripted route completes every selected task in the Mirror, judged by the server's
  advancements;
- the agent's body cannot read the rules or learn which Mirror it is in.

A design that passes statically but fails here has a rule the analyzer misreads (often a tag
or a competing recipe), and should be revised rather than admitted.

# Hard limits

- Never edit advancements, functions or predicates: the success judge must stay fixed.
- Never make a selected task unreachable.
- Only standard 1.19 data-pack mechanisms: recipes, loot tables and tags, through the
  listed operators.
