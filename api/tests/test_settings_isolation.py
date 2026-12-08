"""Isolation der Suite gegen die Entwickler-.env und die Shell."""

from __future__ import annotations

import os

import pytest
from pydantic import AliasChoices, AliasPath
from pydantic.fields import FieldInfo
from settings_isolation import (
    CLEARED_ENV,
    OVERRIDES,
    RULES_ENV,
    apply_test_env,
    discover_direct_env_vars,
    env_names,
    names_for_alias,
    settings_env_names,
    unisolated_fields,
)

from kickbase_agent.config import Settings


def _poison(field_name: str, field: FieldInfo) -> str:
    """Typgueltiger Wert, der nie der isolierte Sollwert ist."""
    if field_name == "database_url":
        return "sqlite:////tmp/kba-leak.db"
    default = field.default
    if isinstance(default, bool):
        return "0" if default else "1"
    if isinstance(default, int):
        return str(default + 1)
    if isinstance(default, float):
        return str(default + 1.0)
    if isinstance(default, str):
        return f"{default}-LEAK"
    raise AssertionError(f"kein Giftwert fuer Settings.{field_name}")


def test_detector_flags_an_armed_live_switch_and_a_leaked_token() -> None:
    leaked = Settings(
        database_url="sqlite:///:memory:",
        kickbase_email="test@example.com",
        kickbase_password="pw",
        agent_approve_live=True,
        agent_auto_purge=True,
        agent_auto_trading=True,
        discord_bot_token="leak-token",
        anthropic_api_key="leak-key",
    )
    drifted = unisolated_fields(leaked)
    assert "agent_approve_live" in drifted
    assert "agent_auto_purge" in drifted
    assert "agent_auto_trading" in drifted
    assert "discord_bot_token" in drifted
    assert "anthropic_api_key" in drifted


def test_autouse_fixture_ignores_dotenv_after_delenv(monkeypatch, tmp_path) -> None:
    """Die Fixture, nicht nur der Helfer: ``delenv`` darf die .env nicht zurueckholen."""
    assert Settings.model_config.get("env_file") is None
    (tmp_path / ".env").write_text(
        "PROTECTED_PLAYER_IDS=\n"
        "AGENT_APPROVE_LIVE=1\n"
        "DISCORD_BOT_TOKEN=leak-token\n"
        "HF_TOKEN=leak-token\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    for name in ("PROTECTED_PLAYER_IDS", "AGENT_APPROVE_LIVE", "DISCORD_BOT_TOKEN", "HF_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    import kickbase_agent.config as cfg

    cfg._settings = None
    got = cfg.get_settings()
    assert got.protected_player_ids == "8329"
    assert got.agent_approve_live is False
    assert got.agent_allow_live is False
    assert got.agent_auto_intents is False
    assert got.agent_self_change is False
    assert got.agent_dry_run is True
    assert got.discord_bot_token == ""
    assert got.kba_remote_api_url == ""
    assert os.environ.get("HF_TOKEN") is None


def test_lowercase_key_cannot_outrank_the_pin(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("agent_approve_live", "1")
    monkeypatch.setenv("kba_remote_api_url", "https://prod.leak/api")
    monkeypatch.setenv("hf_token", "leak-token")
    apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
    got = Settings()
    assert got.agent_approve_live is False
    assert got.kba_remote_api_url == ""
    assert "agent_approve_live" not in os.environ
    assert "kba_remote_api_url" not in os.environ
    assert "hf_token" not in os.environ
    assert os.environ.get("HF_TOKEN") is None


def test_unset_primary_lets_the_operator_alias_through(monkeypatch, tmp_path) -> None:
    """``KBA_API_URL`` fuellt ``kba_remote_api_url``, sobald der Primaername fehlt."""
    monkeypatch.delenv("KBA_REMOTE_API_URL", raising=False)
    monkeypatch.delenv("KBA_REMOTE_API_AUTH", raising=False)
    monkeypatch.setenv("KBA_API_URL", "https://leak.example/api")
    monkeypatch.setenv("KBA_API_AUTH", "leak:secret")

    leaked = Settings()
    assert leaked.kba_remote_api_url == "https://leak.example/api"
    assert leaked.kba_remote_api_auth == "leak:secret"

    apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
    isolated = Settings()
    assert isolated.kba_remote_api_url == ""
    assert isolated.kba_remote_api_auth == ""
    assert os.environ["KBA_API_URL"] == ""
    assert os.environ["KBA_API_AUTH"] == ""


def test_every_settings_field_is_isolated_from_a_poisoned_environment(
    monkeypatch, tmp_path,
) -> None:
    for name, field in Settings.model_fields.items():
        poison = _poison(name, field)
        for env_name in env_names(name, field):
            monkeypatch.setenv(env_name, poison)

    poisoned = Settings()
    assert set(unisolated_fields(poisoned)) == set(Settings.model_fields)

    rules = str(tmp_path / "agent_rules.json")
    apply_test_env(monkeypatch, rules_file=rules)
    isolated = Settings()
    assert unisolated_fields(isolated) == []
    assert os.environ[RULES_ENV] == rules
    assert isolated.agent_approve_live is False
    assert isolated.agent_auto_purge is False
    assert isolated.agent_auto_bonus is False
    assert isolated.agent_auto_trading is False
    assert isolated.discord_bot_token == ""
    assert isolated.claude_code_oauth_token == ""
    assert isolated.cockpit_html_path == ""
    assert isolated.ai_research_on_server is False


def test_direct_environ_reads_are_registered() -> None:
    found = discover_direct_env_vars()
    handled = settings_env_names() | set(CLEARED_ENV) | {RULES_ENV}
    assert found - handled == set()
    assert set(CLEARED_ENV) <= found
    assert RULES_ENV in found


def test_alias_path_and_unknown_override_fail_closed(monkeypatch, tmp_path) -> None:
    with pytest.raises(RuntimeError, match="AliasPath"):
        names_for_alias("nested", AliasPath("MY_NESTED_ENV"))
    with pytest.raises(RuntimeError, match="kein String"):
        names_for_alias("nested", AliasChoices("OK", AliasPath("MY_NESTED_ENV")))
    monkeypatch.setitem(OVERRIDES, "not_a_field", "x")
    with pytest.raises(RuntimeError, match="not_a_field"):
        apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
