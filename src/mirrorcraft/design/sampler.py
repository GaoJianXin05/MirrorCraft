"""Seeded random designer: draws operator changes from the catalog and keeps the valid ones.

Changes are added one at a time; a change is kept only if the pack still passes static
analysis (so it is observable, relevant and route-preserving given the earlier ones). Rarely
used targets are preferred across a suite so a batch covers the catalog evenly.
"""

from __future__ import annotations

import random

from mirrorcraft.design.context import DESIGNERS, DesignContext, DesignFailed, DesignResult
from mirrorcraft.rules.manifest import ChangeSpec, RuleManifest
from mirrorcraft.rules.operators import get_operator


@DESIGNERS.register("sampler")
class SamplerDesigner:
    name = "sampler"
    route_bias = 0.85

    def __init__(self, ctx: DesignContext) -> None:
        self.ctx = ctx
        self.partial_policy = ctx.policy.model_copy(update={"min_changes": 0})

    def _draw(self, rng: random.Random, used_actions: set[str], usage: dict[str, int]) -> ChangeSpec | None:
        weights_by_op = self.ctx.cfg.suite.operator_weights
        entries = [e for e in self.ctx.catalog.entries if e.action not in used_actions]
        if not entries:
            return None
        entry = rng.choices(entries, [1.0 / (1 + usage.get(e.target, 0)) for e in entries])[0]
        ops = [o for o in entry.operators if weights_by_op.get(o, 0) > 0]
        if not ops:
            return None
        op = rng.choices(ops, [weights_by_op[o] for o in ops])[0]
        catalog = self.ctx.catalog
        # mostly items the agent meets on its route anyway, so replacements stay discoverable
        vocab = catalog.route_items if catalog.route_items and rng.random() < self.route_bias else catalog.vocabulary
        params = get_operator(op).sample(rng, self.ctx.view, entry.target, vocab)
        if params is None:
            return None
        return ChangeSpec(op=op, target=entry.target, params=params, rationale="sampled")

    def design(
        self, mirror_id: str, *, seed: int, avoid: set[frozenset[str]], usage: dict[str, int], theme: str = ""
    ) -> DesignResult:
        """``theme`` is ignored: the sampler has no notion of design intent."""
        suite = self.ctx.cfg.suite
        rng = random.Random(seed)
        tasks = [t.id for t in self.ctx.tasks]
        action_of = {e.target: e.action for e in self.ctx.catalog.entries}
        log = []
        for attempt in range(1, suite.max_attempts + 1):
            k = rng.randint(suite.min_changes, suite.max_changes)
            changes: list[ChangeSpec] = []
            used: set[str] = set()
            for _ in range(k * 12):
                if len(changes) >= k:
                    break
                change = self._draw(rng, used, usage)
                if change is None:
                    continue
                trial = RuleManifest(id=mirror_id, selected_tasks=tasks, changes=[*changes, change])
                tev = self.ctx.evaluate(trial, policy=self.partial_policy)
                low, high = self.ctx.policy.warn_route_ratio
                if tev.ok and tev.report and all(t.route_ratio is None or low <= t.route_ratio <= high for t in tev.report.tasks):
                    changes.append(change)
                    used.add(action_of[change.target])
            if len(changes) < suite.min_changes:
                log.append({"attempt": attempt, "result": f"only {len(changes)} valid changes"})
                continue
            manifest = RuleManifest(
                id=mirror_id,
                selected_tasks=tasks,
                changes=changes,
                design_summary=f"{len(changes)} sampled rule changes.",
                provenance={"designer": self.name, "seed": seed, "attempt": attempt},
            )
            ev = self.ctx.evaluate(manifest)
            low, high = self.ctx.policy.warn_route_ratio
            if ev.ok and ev.report and any(t.route_ratio is not None and not low <= t.route_ratio <= high for t in ev.report.tasks):
                log.append({"attempt": attempt, "result": "shortcut or long detour (no Judge to approve it)"})
                continue
            if not ev.ok:
                log.append({"attempt": attempt, "result": "final check failed", "hard_failures": ev.report.hard_failures if ev.report else ev.compile_errors})
                continue
            if suite.distinct and ev.signature() in avoid:
                log.append({"attempt": attempt, "result": "duplicate of an earlier Mirror"})
                continue
            return DesignResult(ev, attempts=attempt, log=log)
        raise DesignFailed(f"{mirror_id}: no valid candidate in {suite.max_attempts} attempts")
