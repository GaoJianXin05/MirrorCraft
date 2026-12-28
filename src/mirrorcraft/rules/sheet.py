"""Rule sheets: the human-readable record of one Mirror (for researchers, never shown to agents)."""

from __future__ import annotations

from mirrorcraft.rules.analyze import StaticReport
from mirrorcraft.rules.manifest import RuleManifest


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_sheet(manifest: RuleManifest, report: StaticReport | None, *, pack_sha256: str | None = None) -> str:
    lines = [f"# Mirror `{manifest.id}`", ""]
    if manifest.design_summary:
        lines += [manifest.design_summary, ""]
    lines += [
        f"- Selected tasks: {', '.join(manifest.selected_tasks) or '(none)'}",
        f"- Content hash: `{manifest.content_hash()}`",
    ]
    if pack_sha256:
        lines.append(f"- Datapack sha256: `{pack_sha256}`")
    if manifest.provenance:
        prov = ", ".join(f"{k}={v}" for k, v in sorted(manifest.provenance.items()) if not isinstance(v, (dict, list)))
        if prov:
            lines.append(f"- Provenance: {prov}")
    lines += ["", "## Changes", "", "| id | operator | target | parameters | rationale |", "|---|---|---|---|---|"]
    for c in manifest.changes:
        params = ", ".join(f"{k}={v}" for k, v in c.params.items()) or "-"
        targets = ", ".join(f"`{t}`" for t in c.targets)
        lines.append(f"| {c.id} | {c.op} | {targets} | {_cell(params)} | {_cell(c.rationale) or '-'} |")
    if report is None:
        return "\n".join(lines) + "\n"
    lines += ["", "## Effective rule changes (static analysis)", ""]
    by_rule: dict[str | None, list] = {}
    for ch in report.changes:
        by_rule.setdefault(ch.rule, []).append(ch)
    for rule in report.rules:
        lines.append(f"- **{rule.id}** ({rule.label}): relevant to {', '.join(rule.relevant_tasks) or 'no task'}")
        for ch in by_rule.get(rule.id, []):
            flags = []
            flags.append("observable: " + (", ".join(ch.reasons) if ch.observable else "no"))
            flags.append("tasks: " + (", ".join(ch.relevant_tasks) or "none"))
            if not ch.encounterable:
                flags.append("shadowed")
            lines.append(f"  - {ch.description} ({'; '.join(flags)})")
    lines += ["", "## Tasks", "", "| task | Vanilla | Mirror | route length | changes on route |", "|---|---|---|---|---|"]
    for t in report.tasks:
        lines.append(
            f"| {t.id} | {'reachable' if t.vanilla_reachable else 'unreachable'} | "
            f"{'reachable' if t.mirror_reachable else 'unreachable'} | {len(t.vanilla_route)} -> {len(t.mirror_route)} | "
            f"{len(t.changes_on_route)} |"
        )
    lines += ["", f"## Verdict: {report.verdict}", ""]
    lines += [f"- HARD: {h}" for h in report.hard_failures]
    lines += [f"- warning: {w}" for w in report.warnings]
    return "\n".join(lines) + "\n"
