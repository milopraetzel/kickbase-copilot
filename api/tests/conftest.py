import tempfile
from pathlib import Path

import pytest
from settings_isolation import apply_test_env, install_process_isolation

_SESSION_RULES = Path(tempfile.mkdtemp(prefix="kba-pytest-")) / "agent_rules.json"


def pytest_configure(config: pytest.Config) -> None:
    """Vor dem Einsammeln. ``server.app`` ruft dabei schon ``get_settings()``."""
    install_process_isolation(rules_file=str(_SESSION_RULES))


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> object:
    """Jedes Test sieht die Pins, nicht die Shell, und eine eigene Regeldatei."""
    apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))
    import kickbase_agent.config as cfg

    cfg._settings = None
    yield
    cfg._settings = None


@pytest.fixture(autouse=True)
def jev_rows(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Jev-Protokoll in Tests (Spec 2026-10-01): nie in eine Datenbank schreiben, sondern
    mitschreiben. Tests, die prüfen, was ein Judge protokolliert, nehmen diese Fixture als
    Argument und lesen die Liste."""
    from kickbase_agent.intel import jev_journal

    rows: list[object] = []
    monkeypatch.setattr(jev_journal, "_writer", rows.extend)
    return rows
