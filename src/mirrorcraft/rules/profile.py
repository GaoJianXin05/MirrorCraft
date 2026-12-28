"""Plain settings models for rule analysis (kept import-light so the config can embed them)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class WorldProfile(BaseModel):
    """What a world offers before any crafting: minable blocks, attackable entities, start items.

    Order matters: when several sources give the same item, the analyzer's typical route uses
    the one listed first (``oak_log`` before ``birch_log``).
    """

    model_config = ConfigDict(extra="forbid")

    blocks: list[str] = Field(
        default_factory=lambda: [
            "oak_log", "birch_log", "spruce_log", "oak_leaves", "dirt", "grass_block", "sand", "gravel", "clay",
            "stone", "deepslate", "andesite", "diorite", "granite", "coal_ore", "deepslate_coal_ore", "iron_ore",
            "deepslate_iron_ore", "copper_ore", "deepslate_copper_ore", "gold_ore", "deepslate_gold_ore",
            "redstone_ore", "deepslate_redstone_ore", "lapis_ore", "deepslate_lapis_ore", "diamond_ore",
            "deepslate_diamond_ore", "obsidian", "sugar_cane",
        ]
    )
    entities: list[str] = Field(default_factory=lambda: ["cow", "sheep", "pig", "chicken"])
    start_items: list[str] = Field(default_factory=list)
    typical_fuels: list[str] = Field(default_factory=lambda: ["coal"])
    """Fuels agents normally smelt with; changes to their sources count as task-relevant."""
    experience: bool = True
    """Whether the agent has experience levels for enchanting (the paper's preset: level 100)."""


class AnalysisPolicy(BaseModel):
    """Which properties are hard requirements (all on by default, as in the paper)."""

    model_config = ConfigDict(extra="forbid")

    min_changes: int = Field(1, ge=0)
    """Fewest effective rule changes (manifest changes, or changed actions for a bare pack)."""
    max_changes: int = Field(12, ge=1)
    require_observable: bool = True
    require_relevant: bool = True
    require_encounterable: bool = True
    require_reachable: bool = True
    warn_route_ratio: tuple[float, float] = (0.75, 2.0)
    """Warn when a task's Mirror route is shorter/longer than these fractions of its Vanilla
    length (shortcuts and heavy scarcity are revision requirements unless requested)."""
    min_route_ratio: float | None = Field(None, ge=0)
    """Hard limit on shortcuts (``null``: leave it to the Judge, as in the paper)."""
    max_route_ratio: float | None = Field(None, ge=1)
    """Hard limit on detours (``null``: leave it to the Judge)."""
