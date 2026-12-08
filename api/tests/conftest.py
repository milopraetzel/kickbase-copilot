import pytest
from settings_isolation import apply_test_env


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    """Jedes Settings-Feld und jede direkte os.environ-Variable isolieren.

    ``apply_test_env`` schaltet ``env_file`` aus. Eine Handliste hier waere der
    Weg, auf dem neue Schalter aus der lokalen .env in die Suite leaken.
    Tests, die einen anderen Wert brauchen, ueberschreiben ihn gezielt.
    """
    apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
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
