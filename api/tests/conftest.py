import importlib.util
import sys
from pathlib import Path

import pytest

_ISOLATION_PATH = Path(__file__).resolve().parent / "settings_isolation.py"
_spec = importlib.util.spec_from_file_location("kba_settings_isolation", _ISOLATION_PATH)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"Test-Isolation nicht ladbar: {_ISOLATION_PATH}")
settings_isolation = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = settings_isolation
_spec.loader.exec_module(settings_isolation)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    """Jedes Settings-Feld auf den Code-Default (siehe settings_isolation.py).

    Eine Handliste hier waere der Weg, auf dem neue Schalter aus der lokalen
    .env in die Suite leaken. Tests, die einen anderen Wert brauchen,
    ueberschreiben ihn gezielt (monkeypatch.setenv).
    """
    settings_isolation.apply_test_env(
        monkeypatch, rules_file=str(tmp_path / "agent_rules.json"),
    )
    import kickbase_agent.config as cfg

    cfg._settings = None
    yield
    cfg._settings = None


@pytest.fixture(autouse=True)
def jev_rows(monkeypatch):
    """Jev-Protokoll in Tests (Spec 2026-10-01): nie in eine Datenbank schreiben, sondern
    mitschreiben. Tests, die prüfen, was ein Judge protokolliert, nehmen diese Fixture als
    Argument und lesen die Liste."""
    from kickbase_agent.intel import jev_journal

    rows: list = []
    monkeypatch.setattr(jev_journal, "_writer", rows.extend)
    return rows
