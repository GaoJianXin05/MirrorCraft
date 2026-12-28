"""Layered, validated configuration.

Precedence (later wins):

    built-in defaults < config files (in order, each may ``extends:`` others)
    < environment variables (``MIRRORCRAFT__SECTION__KEY=value``)
    < command-line overrides (``--set section.key=value``)

Secrets such as API keys are never stored in the config; the config only
names the environment variable that holds them (``llm.api_key_env``).
Relative paths are resolved against the current working directory.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mirrorcraft.core.errors import ConfigError
from mirrorcraft.rules.profile import AnalysisPolicy, WorldProfile

ENV_PREFIX = "MIRRORCRAFT__"

_RESOURCE_ID = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MinecraftConfig(_Section):
    version: str = "1.19"
    """Minecraft Java version id as used by Mojang and Mineflayer (``1.19`` is 1.19.0)."""
    server_jar: Path | None = None
    """Explicit server jar. When unset, the jar cache is used (see ``mirrorcraft server fetch``)."""
    cache_dir: Path | None = None
    """Jar cache directory. Defaults to ``$MIRRORCRAFT_CACHE`` or ``~/.cache/mirrorcraft``."""
    java: str = "java"
    memory: str = "2G"
    jvm_args: list[str] = Field(
        default_factory=lambda: [
            "-Dfile.encoding=UTF-8",
            "-Dsun.stdout.encoding=UTF-8",
            "-Dsun.stderr.encoding=UTF-8",
        ]
    )
    launch: list[str] | None = None
    """Custom launch command template. Placeholders: {java} {memory} {jar} {python}."""
    accept_eula: bool = False
    """Must be set to true by the user after reading https://aka.ms/MinecraftEULA."""
    startup_timeout_s: float = 180.0
    stop_timeout_s: float = 60.0


class ServerConfig(_Section):
    host: str = "127.0.0.1"
    rcon_password: str | None = None
    """RCON password; a random one is generated per instance when unset."""
    view_distance: int = Field(8, ge=2, le=32)
    simulation_distance: int = Field(8, ge=2, le=32)
    max_players: int = Field(4, ge=1)
    online_mode: bool = False
    level_type: str = "minecraft:normal"
    seed: str | None = None
    generate_structures: bool = True
    extra_properties: dict[str, str | int | bool] = Field(default_factory=dict)
    """Additional server.properties entries; they override generated ones."""
    reset_player_state: bool = True
    """Delete playerdata/advancements/stats from each world copy so every episode starts fresh."""
    keep_instance: bool = False
    """Keep the instance directory after the server stops (for debugging)."""
    instances_dir: Path = Path("runs/servers")


class EffectSpec(_Section):
    id: str
    amplifier: int = Field(0, ge=0, le=255)
    seconds: int = Field(1_000_000, ge=1, le=1_000_000)

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not _RESOURCE_ID.match(v):
            raise ValueError(f"not a namespaced id: {v!r}")
        return v


class ControlsConfig(_Section):
    """World and player controls applied to every episode, Vanilla and Mirror alike."""

    difficulty: Literal["peaceful", "easy", "normal", "hard"] = "peaceful"
    time: int | None = 6000
    """Time of day in ticks (6000 = noon); ``null`` leaves it untouched."""
    freeze_time: bool = True
    weather: Literal["clear", "rain", "thunder"] | None = "clear"
    freeze_weather: bool = True
    gamerules: dict[str, bool | int] = Field(
        default_factory=lambda: {
            "doPatrolSpawning": False,
            "doTraderSpawning": False,
            "doInsomnia": False,
        }
    )
    effects: list[EffectSpec] = Field(default_factory=list)
    xp_level: int = Field(0, ge=0)


class EnvConfig(_Section):
    node: str = "node"
    script: Path | None = None
    """Path to env/src/main.js; defaults to the copy in this source tree."""
    username: str = "MirrorBot"
    connect_timeout_s: float = 60.0
    body: dict[str, Any] = Field(default_factory=dict)
    """Options for the Node body (search radii, timeouts, scaffold blocks, ...). Names and
    defaults: DEFAULT_OPTIONS in env/src/body.js, or `mirrorcraft env options`."""

    @field_validator("username")
    @classmethod
    def _check_username(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", v):
            raise ValueError("username must be 3-16 characters of letters, digits or _")
        return v


class LLMConfig(_Section):
    provider: str = "openai-compatible"
    model: str = "deepseek-chat"
    base_url: str | None = None
    api_key_env: str = "MIRRORCRAFT_API_KEY"
    temperature: float = Field(0.7, ge=0.0)
    max_tokens: int = Field(2048, ge=1)
    timeout_s: float = 60.0
    retries: int = Field(2, ge=0)

    def api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        return (environ if environ is not None else os.environ).get(self.api_key_env)


class EpisodeConfig(_Section):
    default_budget: int = Field(50, ge=1)
    budgets: dict[str, int] = Field(default_factory=dict)
    """Per-task action budgets keyed by task id; tasks not listed use ``default_budget``."""

    def budget_for(self, task: str) -> int:
        return self.budgets.get(task, self.default_budget)


class RulesConfig(_Section):
    """How rule datapacks are analyzed (Appendix F's construction checks, made configurable)."""

    world: WorldProfile = Field(default_factory=WorldProfile)
    """What the static analyzer assumes a world offers (minable blocks, mobs, start items)."""
    policy: AnalysisPolicy = Field(default_factory=AnalysisPolicy)
    operators: list[str] | None = None
    """Operators a designer may use (``None``: every registered operator)."""


DEFAULT_OPERATOR_WEIGHTS = {
    "recipe_output": 1.0,
    "recipe_ingredient": 1.0,
    "recipe_station": 0.5,
    "recipe_remove": 0.3,
    "loot_replace": 1.0,
    "loot_count": 0.7,
    "loot_extra": 0.5,
    "tool_tier": 1.0,
}


class SuiteConfig(_Section):
    """A batch of Mirror rule packs generated, checked and frozen together."""

    id: str = "suite"
    tasks: list[str] = Field(default_factory=lambda: ["iron_armor", "diamond", "enchantment"])
    """Tasks every Mirror in the suite must stay solvable for (and be relevant to)."""
    mirrors: int = Field(10, ge=1)
    seed: int = 0
    id_format: str = "m{index:03d}"
    """Mirror ids, e.g. ``M{index:02d}`` for the paper's M01-M06."""
    designer: str = "sampler"
    """Registered designer: ``sampler`` (seeded random operators) or ``llm`` (Designer/Judge loop)."""
    seed_spec: Literal["sampler", "none"] = "sampler"
    """Where the LLM Designer starts: a complete sampler-generated spec (paper F.1) or nothing."""
    judge: Literal["static", "llm"] = "llm"
    """``llm``: an LLM Judge reviews each statically valid candidate (designer ``llm`` only)."""
    min_changes: int = Field(2, ge=1)
    max_changes: int = Field(6, ge=1)
    operator_weights: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_OPERATOR_WEIGHTS))
    max_attempts: int = Field(40, ge=1)
    """Candidates the sampler tries per Mirror before giving up."""
    max_sessions: int = Field(3, ge=1)
    """LLM design sessions per Mirror (a Judge ``reject`` starts a new session)."""
    max_rounds: int = Field(3, ge=1)
    """Designer/Judge revision rounds per design session."""
    distinct: bool = True
    """Reject a candidate whose set of changed actions equals an earlier Mirror's."""
    constraints: str = ""
    """Free-text user constraints given to the LLM Designer (all Mirrors)."""
    themes: list[str] = Field(default_factory=list)
    """Per-Mirror design themes, used in order (Mirror i gets themes[i % len])."""
    llm: dict[str, Any] = Field(default_factory=dict)
    """Overrides of the ``llm`` section for the Designer and Judge (e.g. a larger max_tokens)."""
    prompts_dir: Path | None = None
    """Directory with your own designer_system.md / judge_system.md (defaults: built-in prompts)."""
    output_dir: Path = Path("runs/suites")

    @model_validator(mode="after")
    def _check(self) -> SuiteConfig:
        if self.min_changes > self.max_changes:
            raise ValueError("suite.min_changes must not exceed suite.max_changes")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", self.id):
            raise ValueError("suite.id must be lowercase letters, digits, _ . -")
        try:
            sample = self.id_format.format(index=1)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"suite.id_format must use only {{index}}: {exc}") from None
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", sample):
            raise ValueError(f"suite.id_format gives an invalid id {sample!r}")
        if sample == self.id_format.format(index=2):
            raise ValueError("suite.id_format must contain {index} so Mirror ids differ")
        return self


class ValidationConfig(_Section):
    """On-server validation of rule packs (``mirrorcraft suite validate``, paper Section 3.7)."""

    world: Path | None = None
    """World template to validate in. Default: a fresh superflat world, with the resources an
    action needs placed next to the player (resource placement is a world property, checked when
    worlds are generated)."""
    level_type: str = "minecraft:flat"
    """Level type of the fresh validation world when ``world`` is unset."""
    controls: int = Field(6, ge=0)
    """Unchanged route actions per Mirror whose results must be identical in both worlds."""
    routes: bool = True
    """Complete every selected task with a scripted route on the server."""
    max_route_actions: int = Field(300, ge=10)
    probe_retries: int = Field(1, ge=0)
    """Re-run a disagreeing probe this many times (a drop can roll out of reach)."""
    session_retries: int = Field(1, ge=0)
    """Re-run a world after an infrastructure fault (server crash, disconnect), as in the paper."""
    isolation: bool = True
    """Check that the body cannot learn server rules or the Mirror's identity."""

    # tuning knobs: the defaults are reasonable, none of them is part of the paper's protocol
    route_batch: dict[str, int] = Field(default_factory=lambda: {"mine": 4, "attack": 4, "smelt": 6})
    """Most blocks, mobs or furnace items one route action handles (other skills: one)."""
    route_patience: float = Field(6.0, gt=0)
    """Empty actions in a row a route tolerates, in expected items' worth (loot is random)."""
    route_max_stalls: int = Field(20, ge=1)
    """Upper bound on empty actions in a row, however rare the item."""
    probe_weapon: str = "iron_sword"
    """Given before attack probes; it only speeds up the kill (no Looting, drops unchanged)."""
    probe_fuel: str = "coal"
    """Given with every smelting probe."""
    reset_radius: int = Field(6, ge=3)
    """Half-width of the area cleared around the player before each probe and route."""
    settle_seconds: float = Field(0.5, ge=0)
    """Wait after RCON places blocks or mobs, so they reach the body's client."""


class MirrorCraftConfig(_Section):
    name: str = "untitled"
    minecraft: MinecraftConfig = Field(default_factory=MinecraftConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    controls: ControlsConfig = Field(default_factory=ControlsConfig)
    env: EnvConfig = Field(default_factory=EnvConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    episode: EpisodeConfig = Field(default_factory=EpisodeConfig)
    tasks: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """Extra or overridden tasks: ``{id: {goal, milestones, budget}}`` (see mirrorcraft.tasks)."""
    rules: RulesConfig = Field(default_factory=RulesConfig)
    suite: SuiteConfig = Field(default_factory=SuiteConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)

    @model_validator(mode="after")
    def _check_tasks(self) -> MirrorCraftConfig:
        from mirrorcraft.tasks import load_tasks

        known = load_tasks(self.tasks)
        missing = [t for t in self.suite.tasks if t not in known]
        if missing:
            raise ValueError(f"suite.tasks names unknown tasks {missing}; known: {sorted(known)}")
        return self

    def task_specs(self):  # type: ignore[no-untyped-def]
        from mirrorcraft.tasks import load_tasks

        return load_tasks(self.tasks)

    def redacted(self) -> dict[str, Any]:
        """JSON-able dump with secrets masked, for display and logs."""
        data = self.model_dump(mode="json")
        if data["server"].get("rcon_password"):
            data["server"]["rcon_password"] = "***"
        return data


# --------------------------------------------------------------------------- loading


def deep_merge(base: Any, over: Any) -> Any:
    """Recursively merge mappings; any other value in ``over`` replaces ``base``."""
    if isinstance(base, Mapping) and isinstance(over, Mapping):
        out = dict(base)
        for key, value in over.items():
            out[key] = deep_merge(base.get(key), value) if key in base else value
        return out
    return over


def set_dotted(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        raise ConfigError(f"empty key in override {dotted!r}")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _parse_scalar(text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return text


def load_yaml_file(path: Path, _seen: tuple[Path, ...] = ()) -> dict[str, Any]:
    """Load one YAML config file, following ``extends:`` (a path or list of paths)."""
    path = path.resolve()
    if path in _seen:
        chain = " -> ".join(str(p) for p in (*_seen, path))
        raise ConfigError(f"circular extends: {chain}")
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    parents = data.pop("extends", None)
    if parents is None:
        return data
    if isinstance(parents, str):
        parents = [parents]
    merged: dict[str, Any] = {}
    for parent in parents:
        parent_path = (path.parent / parent) if not Path(parent).is_absolute() else Path(parent)
        merged = deep_merge(merged, load_yaml_file(parent_path, (*_seen, path)))
    return deep_merge(merged, data)


def env_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        dotted = ".".join(part.lower() for part in key[len(ENV_PREFIX):].split("__"))
        set_dotted(out, dotted, _parse_scalar(value))
    return out


def cli_overrides(pairs: Iterable[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ConfigError(f"override must look like key.path=value, got {pair!r}")
        key, value = pair.split("=", 1)
        set_dotted(out, key.strip(), _parse_scalar(value))
    return out


def load_config(
    files: Sequence[Path | str] = (),
    overrides: Iterable[str] = (),
    environ: Mapping[str, str] | None = None,
) -> MirrorCraftConfig:
    data: dict[str, Any] = {}
    for file in files:
        data = deep_merge(data, load_yaml_file(Path(file)))
    data = deep_merge(data, env_overrides(os.environ if environ is None else environ))
    data = deep_merge(data, cli_overrides(overrides))
    try:
        return MirrorCraftConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(str(exc)) from exc


def load_dotenv(path: Path, environ: dict[str, str] | None = None) -> None:
    """Minimal ``.env`` loader: KEY=VALUE lines, never overrides existing variables."""
    target = os.environ if environ is None else environ
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not match or line.lstrip().startswith("#"):
            continue
        key, value = match.group(1), match.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        target.setdefault(key, value)
