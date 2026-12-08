"""Test-Prozess sieht die Entwickler-.env nicht.

``Settings`` laedt ``env_file=".env"``. Ein ``delenv`` wuerde die Datei deshalb
wieder einlesen, und pydantic-settings ist case-insensitiv: ein spaeterer
Key ``agent_approve_live`` schlaegt ``AGENT_APPROVE_LIVE``. ``apply_test_env``
schaltet die Datei aus, entfernt jede Gross-/Kleinschreibung der betroffenen
Namen und pinnt ``Settings.model_fields`` inklusive ``AliasChoices``.

Direkt gelesene Namen (``os.environ``, kein Settings-Feld) stehen in
``CLEARED_ENV``. ``discover_direct_env_vars`` muss dieselbe Menge finden —
ein neues ``os.environ.get("…")`` faellt sonst auf.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest
from pydantic import AliasChoices, AliasPath
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from kickbase_agent.config import Settings

#: Abweichungen vom Feld-Default. ``database_url`` hat keinen Default;
#: Login-Tests erwarten die Platzhalter.
OVERRIDES: dict[str, str] = {
    "database_url": "sqlite:///:memory:",
    "kickbase_email": "test@example.com",
    "kickbase_password": "pw",
}

#: ``os.environ``-Namen, die kein Settings-Feld sind. Abwesend, nicht leer:
#: ``HF_MODEL_ID=""`` wuerde den Default-Modellnamen ersetzen.
CLEARED_ENV: frozenset[str] = frozenset({
    "HF_TOKEN",
    "HF_MODEL_ID",
    "KBA_LEARNINGS_PATH",
    "KBA_COMMITS_PATH",
    "KBA_WORKER_RUNTIME",
    "KBA_API_HOST",
    "KBA_API_PORT",
    "KBA_API_RELOAD",
})
RULES_ENV = "AGENT_RULES_FILE"

_SRC = Path(__file__).resolve().parents[2] / "src" / "kickbase_agent"


def names_for_alias(field_name: str, alias: object) -> list[str]:
    """Env-Namen aus dem Alias. Unbekannte Formen brechen ab, statt sie zu schlucken."""
    if alias is None:
        return []
    if isinstance(alias, str):
        return [alias.upper()]
    if isinstance(alias, AliasChoices):
        names: list[str] = []
        for choice in alias.choices:
            if isinstance(choice, AliasPath) or not isinstance(choice, str):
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


def env_names(field_name: str, field: FieldInfo) -> tuple[str, ...]:
    """Alle Env-Namen, die pydantic-settings fuer das Feld liest."""
    prefix = Settings.model_config.get("env_prefix") or ""
    if prefix:
        raise RuntimeError(
            f"Settings.env_prefix={prefix!r} ist nicht isoliert — "
            "die Suite wuerde die falschen Variablen pinnen."
        )
    found = names_for_alias(field_name, field.validation_alias)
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
    """Wert, den die Suite fuer dieses Feld sehen muss."""
    _check_overrides()
    if field_name in OVERRIDES:
        return OVERRIDES[field_name]
    if field.is_required() or field.default is PydanticUndefined:
        raise RuntimeError(
            f"Settings.{field_name} hat keinen Default. Trag den Env-String in "
            "tests/_support/settings_isolation.py:OVERRIDES ein."
        )
    return field.default


def env_pin(field_name: str, field: FieldInfo) -> str:
    """Env-Darstellung von ``isolated_value`` (bool als 0/1, wie der restliche Code)."""
    value = isolated_value(field_name, field)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return value
    raise RuntimeError(
        f"Settings.{field_name}: isolierter Wert {value!r} ist kein str, bool, int "
        "oder float. OVERRIDES braucht den Env-String, nicht None oder eine Liste."
    )


def _pins(rules_file: str) -> dict[str, str | None]:
    """Kanonischer Env-Name -> Pin. ``None`` heisst: Name muss abwesend sein."""
    pins: dict[str, str | None] = {name: None for name in CLEARED_ENV}
    for field_name, field in Settings.model_fields.items():
        pin = env_pin(field_name, field)
        for env_name in env_names(field_name, field):
            pins[env_name] = pin
    if RULES_ENV in pins and pins[RULES_ENV] is not None:
        raise RuntimeError(f"{RULES_ENV} ist schon ein Settings-Pin")
    pins[RULES_ENV] = rules_file
    return pins


def apply_test_env(monkeypatch: pytest.MonkeyPatch, *, rules_file: str) -> None:
    """Schaltet ``.env`` aus und setzt jeden bekannten Env-Namen auf den isolierten Wert."""
    _check_overrides()
    # ``delenv`` darf nicht auf die Entwickler-.env zurueckfallen.
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    pins = _pins(rules_file)
    wanted = {key.upper() for key in pins}
    for key in list(os.environ):
        if key.upper() in wanted:
            monkeypatch.delenv(key, raising=False)
    for key, value in pins.items():
        if value is not None:
            monkeypatch.setenv(key, value)


def unisolated_fields(settings: Settings) -> list[str]:
    """Feldnamen, deren Wert nicht der isolierte Sollwert ist."""
    return [
        name
        for name, field in Settings.model_fields.items()
        if getattr(settings, name) != isolated_value(name, field)
    ]


def settings_env_names() -> set[str]:
    names: set[str] = set()
    for field_name, field in Settings.model_fields.items():
        names.update(env_names(field_name, field))
    return names


def _is_environ(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "environ"


def _environ_key(node: ast.AST) -> ast.AST | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and _is_environ(node.func.value)
        and node.args
    ):
        return node.args[0]
    if isinstance(node, ast.Subscript) and _is_environ(node.value):
        return node.slice
    return None


def _module_consts(tree: ast.AST) -> dict[str, str]:
    consts: dict[str, str] = {}
    for node in tree.body if isinstance(tree, ast.Module) else []:
        target: ast.AST | None = None
        value: ast.AST | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            consts[target.id] = value.value
    return consts


def _passthrough(tree: ast.AST) -> dict[str, dict[str, int]]:
    """Funktionsname -> Parameter, der an ``os.environ`` durchgereicht wird, -> Index."""
    found: dict[str, dict[str, int]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        params = [arg.arg for arg in node.args.args]
        used: dict[str, int] = {}
        for child in ast.walk(node):
            key = _environ_key(child)
            if isinstance(key, ast.Name) and key.id in params:
                used[key.id] = params.index(key.id)
        if used:
            found[node.name] = used
    return found


def _call_arg(call: ast.Call, param: str, index: int) -> ast.AST | None:
    if len(call.args) > index:
        return call.args[index]
    for keyword in call.keywords:
        if keyword.arg == param:
            return keyword.value
    return None


def discover_direct_env_vars(root: Path | None = None) -> set[str]:
    """String-Namen, die ``api/src`` direkt aus ``os.environ`` liest.

    Nicht aufloesbare Zugriffe (Variable, kein Modul-Konstante) werfen, statt
    still zu fehlen.
    """
    found: set[str] = set()
    dynamic: list[str] = []
    base = root or _SRC
    for path in sorted(base.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts = _module_consts(tree)
        passed = _passthrough(tree)
        param_names = {name for mapping in passed.values() for name in mapping}
        rel = path.relative_to(base)
        for node in ast.walk(tree):
            key = _environ_key(node)
            if key is None:
                continue
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                found.add(key.value)
            elif isinstance(key, ast.Name) and key.id in consts:
                found.add(consts[key.id])
            elif isinstance(key, ast.Name) and key.id in param_names:
                continue
            else:
                dynamic.append(f"{rel}:{node.lineno}")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            mapping = passed.get(node.func.id)
            if mapping is None:
                continue
            for param, index in mapping.items():
                value = _call_arg(node, param, index)
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found.add(value.value)
                elif value is not None:
                    dynamic.append(f"{rel}:{node.lineno}:{param}")
    if dynamic:
        raise RuntimeError(
            "os.environ-Zugriff nicht aufloesbar: " + ", ".join(dynamic)
        )
    return found
