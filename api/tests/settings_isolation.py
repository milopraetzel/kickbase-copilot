"""Test-Prozess sieht die Entwickler-.env nicht.

Frueher stand in ``conftest.py`` eine Handliste der Env-Variablen, die Tests
neutralisieren. Die ist zweimal nachgezogen worden (24. und 25.08.: Remote-URL
legte echte Vorhaben an, Write-Token machte Intent-Tests zu 401). Danach
ergaenzte Schalter fehlten auf der Liste — ``AGENT_APPROVE_LIVE``,
``AGENT_AUTO_PURGE``, ``AGENT_AUTO_TRADING``, Discord-Token, API-Keys — und
eine lokale ``.env`` hat die Suite still veraendert.

Der Pin laeuft deshalb ueber ``Settings.model_fields``: ein neues Feld ist
isoliert, ohne dass jemand die Liste anfasst. ``AliasChoices`` werden
mitgesetzt (``KBA_API_URL`` neben ``KBA_REMOTE_API_URL``). Ist der Primaername
leer, gewinnt er; ist er *nicht gesetzt*, gewinnt der Alias aus der Umgebung.
"""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from kickbase_agent.config import Settings

#: Abweichungen vom Feld-Default, die der bisherige Fixture-Vertrag festschreibt.
#: ``database_url`` hat keinen Default; Login-Tests erwarten die Platzhalter.
OVERRIDES: dict[str, object] = {
    "database_url": "sqlite:///:memory:",
    "kickbase_email": "test@example.com",
    "kickbase_password": "pw",
}


def env_names(field_name: str, field: FieldInfo) -> tuple[str, ...]:
    """Alle Env-Namen, die pydantic-settings fuer das Feld liest."""
    alias = field.validation_alias
    found: list[str] = []
    if isinstance(alias, AliasChoices):
        found.extend(choice.upper() for choice in alias.choices if isinstance(choice, str))
    elif isinstance(alias, str):
        found.append(alias.upper())
    primary = field_name.upper()
    if primary not in found:
        found.append(primary)
    return tuple(dict.fromkeys(found))


def isolated_value(field_name: str, field: FieldInfo) -> object:
    """Wert, den die Suite fuer dieses Feld sehen muss."""
    if field_name in OVERRIDES:
        return OVERRIDES[field_name]
    if field.is_required() or field.default is PydanticUndefined:
        raise RuntimeError(
            f"Settings.{field_name} hat keinen Default. Trag den Test-Wert in "
            "tests/settings_isolation.py:OVERRIDES ein — sonst liest die Suite "
            "die Entwickler-.env."
        )
    return field.default


def env_pin(field_name: str, field: FieldInfo) -> str:
    """Env-Darstellung von ``isolated_value`` (bool als 0/1, wie der restliche Code)."""
    value = isolated_value(field_name, field)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, str):
        return value
    raise RuntimeError(
        f"Settings.{field_name} laesst sich nicht als Env-Pin darstellen ({value!r}). "
        "Ergaenze OVERRIDES in tests/settings_isolation.py."
    )


def apply_test_env(monkeypatch: Any, *, rules_file: str) -> None:
    """Setzt jeden Settings-Env-Namen auf den isolierten Wert."""
    for name, field in Settings.model_fields.items():
        pin = env_pin(name, field)
        for env_name in env_names(name, field):
            monkeypatch.setenv(env_name, pin)
    # Kein Settings-Feld, steuert aber, welche Regeldatei die Suite liest.
    monkeypatch.setenv("AGENT_RULES_FILE", rules_file)


def unisolated_fields(settings: Settings) -> list[str]:
    """Feldnamen, deren Wert nicht der isolierte Sollwert ist."""
    return [
        name
        for name, field in Settings.model_fields.items()
        if getattr(settings, name) != isolated_value(name, field)
    ]
