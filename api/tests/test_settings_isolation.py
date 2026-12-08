"""Isolation der Suite gegen die Entwickler-.env.

Ein neues ``Settings``-Feld, das hier nicht neutralisiert wird, aendert
Testergebnisse je nach lokaler ``.env`` — bis hin zu echten Writes.
"""

from __future__ import annotations

import os

import kba_settings_isolation as iso
from pydantic.fields import FieldInfo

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
    """Das Loch der Handliste: Freigabe-Pfad scharf und ein Bot-Token im Prozess."""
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
    drifted = iso.unisolated_fields(leaked)
    assert "agent_approve_live" in drifted
    assert "agent_auto_purge" in drifted
    assert "agent_auto_trading" in drifted
    assert "discord_bot_token" in drifted
    assert "anthropic_api_key" in drifted


def test_unset_primary_lets_the_operator_alias_through(monkeypatch, tmp_path) -> None:
    """``KBA_API_URL`` fuellt ``kba_remote_api_url``, sobald der Primaername fehlt.

    Genau so ist die Remote-URL aus der ``.env`` in die Suite gelaufen, wenn nur
    ``KBA_REMOTE_API_URL`` geleert wurde.
    """
    monkeypatch.delenv("KBA_REMOTE_API_URL", raising=False)
    monkeypatch.delenv("KBA_REMOTE_API_AUTH", raising=False)
    monkeypatch.setenv("KBA_API_URL", "https://leak.example/api")
    monkeypatch.setenv("KBA_API_AUTH", "leak:secret")

    leaked = Settings(_env_file=None)
    assert leaked.kba_remote_api_url == "https://leak.example/api"
    assert leaked.kba_remote_api_auth == "leak:secret"

    iso.apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
    isolated = Settings(_env_file=None)
    assert isolated.kba_remote_api_url == ""
    assert isolated.kba_remote_api_auth == ""
    assert os.environ["KBA_API_URL"] == ""
    assert os.environ["KBA_API_AUTH"] == ""


def test_every_settings_field_is_isolated_from_a_poisoned_environment(
    monkeypatch, tmp_path,
) -> None:
    """Gift auf jedem Feld und jedem Alias; nach dem Pin bleibt kein Gift uebrig."""
    for name, field in Settings.model_fields.items():
        poison = _poison(name, field)
        for env_name in iso.env_names(name, field):
            monkeypatch.setenv(env_name, poison)

    poisoned = Settings(_env_file=None)
    assert iso.unisolated_fields(poisoned), "Gift hat kein Feld verlassen — Test ist blind"

    rules = str(tmp_path / "agent_rules.json")
    iso.apply_test_env(monkeypatch, rules_file=rules)
    isolated = Settings(_env_file=None)
    assert iso.unisolated_fields(isolated) == []
    assert os.environ["AGENT_RULES_FILE"] == rules
    assert isolated.agent_approve_live is False
    assert isolated.agent_auto_purge is False
    assert isolated.agent_auto_bonus is False
    assert isolated.agent_auto_trading is False
    assert isolated.discord_bot_token == ""
    assert isolated.claude_code_oauth_token == ""
    assert isolated.cockpit_html_path == ""
    assert isolated.ai_research_on_server is False
