from __future__ import annotations

from pathlib import Path

import pytest

from conftest import REPO
from mirrorcraft.core.config import MirrorCraftConfig, load_config, load_dotenv
from mirrorcraft.core.errors import ConfigError


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_are_valid() -> None:
    cfg = load_config(environ={})
    assert cfg.minecraft.version == "1.19"
    assert cfg.minecraft.accept_eula is False
    assert cfg.controls.difficulty == "peaceful"
    assert cfg.episode.budget_for("anything") == 50


def test_paper_preset_loads() -> None:
    cfg = load_config([REPO / "presets" / "paper" / "config.yaml"], environ={})
    assert cfg.name == "mirrorcraft-paper-v2"
    assert cfg.controls.xp_level == 100
    assert [e.id for e in cfg.controls.effects] == [
        "minecraft:haste",
        "minecraft:speed",
        "minecraft:resistance",
        "minecraft:strength",
    ]
    assert cfg.episode.budget_for("enchantment") == 75
    assert cfg.episode.budget_for("diamond") == 50
    assert cfg.llm.temperature == 0.7 and cfg.llm.max_tokens == 2048


def test_layering_precedence(tmp_path: Path) -> None:
    base = write(tmp_path / "base.yaml", "llm: {temperature: 0.1, model: base}\nepisode: {default_budget: 10}\n")
    child = write(tmp_path / "child.yaml", "extends: base.yaml\nllm: {model: child}\n")
    cfg = load_config([child], environ={})
    assert (cfg.llm.model, cfg.llm.temperature, cfg.episode.default_budget) == ("child", 0.1, 10)

    cfg = load_config([child], environ={"MIRRORCRAFT__LLM__TEMPERATURE": "0.3"})
    assert cfg.llm.temperature == 0.3

    cfg = load_config(
        [child],
        overrides=["llm.temperature=0.5", "episode.budgets.diamond=99"],
        environ={"MIRRORCRAFT__LLM__TEMPERATURE": "0.3"},
    )
    assert cfg.llm.temperature == 0.5
    assert cfg.episode.budget_for("diamond") == 99


def test_later_files_win(tmp_path: Path) -> None:
    a = write(tmp_path / "a.yaml", "name: a\nserver: {view_distance: 4}\n")
    b = write(tmp_path / "b.yaml", "name: b\n")
    cfg = load_config([a, b], environ={})
    assert cfg.name == "b" and cfg.server.view_distance == 4


@pytest.mark.parametrize(
    "text",
    [
        "llm: {modle: typo}\n",  # unknown key
        "controls: {difficulty: impossible}\n",  # bad literal
        "controls: {effects: [{id: 'Haste'}]}\n",  # not a namespaced id
        "env: {username: 'bad name!'}\n",
    ],
)
def test_invalid_config_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        load_config([write(tmp_path / "c.yaml", text)], environ={})


def test_circular_extends(tmp_path: Path) -> None:
    write(tmp_path / "a.yaml", "extends: b.yaml\n")
    write(tmp_path / "b.yaml", "extends: a.yaml\n")
    with pytest.raises(ConfigError, match="circular"):
        load_config([tmp_path / "a.yaml"], environ={})


def test_bad_override_syntax() -> None:
    with pytest.raises(ConfigError):
        load_config(overrides=["no-equals-sign"], environ={})


def test_secrets_stay_out_of_config(tmp_path: Path) -> None:
    cfg = MirrorCraftConfig.model_validate({"server": {"rcon_password": "hunter2"}, "llm": {"api_key_env": "MY_KEY"}})
    assert cfg.redacted()["server"]["rcon_password"] == "***"
    assert cfg.llm.api_key({"MY_KEY": "sk-test"}) == "sk-test"
    assert cfg.llm.api_key({}) is None


def test_dotenv_does_not_override(tmp_path: Path) -> None:
    env = {"KEEP": "original"}
    dotenv = write(tmp_path / ".env", "# comment\nKEEP=changed\nNEW='quoted value'\n")
    load_dotenv(dotenv, env)
    assert env == {"KEEP": "original", "NEW": "quoted value"}
