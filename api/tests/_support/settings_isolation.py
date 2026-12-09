"""Test-Prozess sieht die Entwickler-.env und fremde Shell-Variablen nicht.

``apply_test_env`` laeuft in der Fixture. ``install_process_isolation`` laeuft
schon in ``pytest_configure``, vor dem Import von ``server.app`` (der beim
Einsammeln ``get_settings()`` aufruft).

Behalten werden nur System- und Werkzeug-Variablen. Alles andere — Settings,
``HF_TOKEN``, ``HTTP_PROXY``, kleingeschriebene Zwillinge — wird geloescht
und, wo noetig, neu gesetzt. Dateiquellen (``.env``, Secrets, JSON) sind aus.
"""

from __future__ import annotations

import os

import pytest
from pydantic import AliasChoices
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from kickbase_agent.config import Settings

#: Python-Werte, nicht Env-Strings. ``database_url`` hat keinen Default.
OVERRIDES: dict[str, object] = {
    "database_url": "sqlite:///:memory:",
    "kickbase_email": "test@example.com",
    "kickbase_password": "pw",
}

RULES_ENV = "AGENT_RULES_FILE"

#: Dateien, aus denen pydantic-settings sonst nach einem ``delenv`` liest.
_FILE_SOURCES = ("env_file", "json_file", "yaml_file", "toml_file", "secrets_dir")

_KEEP_EXACT = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TZ",
    "TMPDIR", "TMP", "TEMP", "PWD", "VIRTUAL_ENV", "CI", "UV",
})
_KEEP_PREFIXES = (
    "LC_", "PYTHON", "PYTEST_", "UV_", "XDG_", "GITHUB_", "RUNNER_",
    "SSL_CERT", "REQUESTS_CA", "CURL_CA", "COVERAGE_", "GIT_",
)


def _keep(key: str) -> bool:
    folded = key.upper()
    return folded in _KEEP_EXACT or any(folded.startswith(prefix) for prefix in _KEEP_PREFIXES)


def names_for_alias(field_name: str, alias: object) -> list[str]:
    """Env-Namen aus dem Alias. Unbekannte Formen brechen ab."""
    if alias is None:
        return []
    if isinstance(alias, str):
        return [alias.upper()]
    if isinstance(alias, AliasChoices):
        names: list[str] = []
        for choice in alias.choices:
            if not isinstance(choice, str):
                raise RuntimeError(
                    f"Settings.{field_name}: Alias {choice!r} ist kein String. "
                    "Die Suite wuerde ihn nicht pinnen."
                )
            names.append(choice.upper())
        return names
    raise RuntimeError(
        f"Settings.{field_name}: Alias-Typ {type(alias).__name__} ist unbekannt. "
        "Die Suite wuerde ihn nicht pinnen."
    )


def _reject_unsupported_config() -> None:
    for key in ("env_prefix", "env_nested_delimiter"):
        value = Settings.model_config.get(key) or ""
        if value:
            raise RuntimeError(
                f"Settings.{key}={value!r} ist nicht isoliert — "
                "die Suite wuerde die falschen Variablen pinnen."
            )


def env_names(field_name: str, field: FieldInfo) -> tuple[str, ...]:
    """Alle Env-Namen, die dieses Feld aus der Umgebung lesen kann."""
    _reject_unsupported_config()
    found = names_for_alias(field_name, field.validation_alias)
    # ``Field(alias=...)`` setzt in Pydantic 2 meist auch ``validation_alias``.
    # Liegt der Alias nur in ``field.alias``, soll er trotzdem nicht durchrutschen.
    if isinstance(field.alias, str) and field.alias:
        found.append(field.alias.upper())
    primary = field_name.upper()
    if primary not in found:
        found.append(primary)
    return tuple(dict.fromkeys(found))


def _check_overrides() -> None:
    unknown = sorted(set(OVERRIDES) - set(Settings.model_fields))
    if unknown:
        raise RuntimeError(
            "OVERRIDES enthaelt kein Settings-Feld: " + ", ".join(unknown)
        )


def isolated_value(field_name: str, field: FieldInfo) -> object:
    """Python-Wert, den die Suite fuer dieses Feld sehen muss."""
    if field_name in OVERRIDES:
        return OVERRIDES[field_name]
    if field.is_required() or field.default is PydanticUndefined:
        raise RuntimeError(
            f"Settings.{field_name} hat keinen Default. Trag den Python-Wert in "
            "tests/_support/settings_isolation.py:OVERRIDES ein."
        )
    return field.default


def env_pin(field_name: str, field: FieldInfo) -> str:
    """Env-Darstellung von ``isolated_value`` (bool als 0/1)."""
    value = isolated_value(field_name, field)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return value
    raise RuntimeError(
        f"Settings.{field_name}: isolierter Wert {value!r} ist kein str, bool, int "
        "oder float."
    )


def _pins(rules_file: str) -> dict[str, str]:
    _check_overrides()
    pins: dict[str, str] = {}

    def put(key: str, value: str) -> None:
        previous = pins.get(key)
        if previous is not None and previous != value:
            raise RuntimeError(f"{key} kollidiert: {previous!r} gegen {value!r}")
        pins[key] = value

    for field_name, field in Settings.model_fields.items():
        pin = env_pin(field_name, field)
        for env_name in env_names(field_name, field):
            put(env_name, pin)
    put(RULES_ENV, rules_file)
    return pins


def _disable_file_sources(monkeypatch: pytest.MonkeyPatch | None) -> None:
    for key in _FILE_SOURCES:
        if monkeypatch is None:
            Settings.model_config[key] = None
        else:
            monkeypatch.setitem(Settings.model_config, key, None)


def _strip(monkeypatch: pytest.MonkeyPatch | None) -> None:
    for key in list(os.environ):
        if _keep(key):
            continue
        if monkeypatch is None:
            del os.environ[key]
        else:
            monkeypatch.delenv(key, raising=False)


def _apply(monkeypatch: pytest.MonkeyPatch | None, *, rules_file: str) -> None:
    _disable_file_sources(monkeypatch)
    _strip(monkeypatch)
    pins = _pins(rules_file)
    for key, value in pins.items():
        if monkeypatch is None:
            os.environ[key] = value
        else:
            monkeypatch.setenv(key, value)


def install_process_isolation(*, rules_file: str) -> None:
    """Vor der Collection: gilt fuer den Rest des Test-Prozesses."""
    _apply(None, rules_file=rules_file)


def apply_test_env(monkeypatch: pytest.MonkeyPatch, *, rules_file: str) -> None:
    """Pro Test, ruecksetzbar. ``rules_file`` zeigt auf das Test-tmp."""
    _apply(monkeypatch, rules_file=rules_file)
