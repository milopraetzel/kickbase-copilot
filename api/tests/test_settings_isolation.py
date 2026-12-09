"""Isolation der Suite gegen Shell und ``.env``, inklusive Collection."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from pydantic import AliasPath, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from settings_isolation import (
    OVERRIDES,
    apply_test_env,
    env_names,
    names_for_alias,
)

from kickbase_agent.config import Settings


def test_apply_drops_shell_poison_and_case_variants(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HF_TOKEN", "leak-token")
    monkeypatch.setenv("hf_token", "leak-token")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("agent_approve_live", "1")
    monkeypatch.setenv("KBA_LEARNINGS_PATH", "/tmp/foreign-learnings.md")
    apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))

    got = Settings()
    assert got.agent_approve_live is False
    assert got.agent_dry_run is True
    assert got.agent_allow_live is False
    assert got.database_url == "sqlite:///:memory:"
    assert got.discord_bot_token == ""
    assert got.kba_remote_api_url == ""
    assert os.environ.get("HF_TOKEN") is None
    assert os.environ.get("hf_token") is None
    assert os.environ.get("HTTP_PROXY") is None
    assert os.environ.get("KBA_LEARNINGS_PATH") is None
    assert "agent_approve_live" not in os.environ
    assert os.environ.get("PATH")


def test_field_alias_is_an_env_name() -> None:
    """``Field(alias=...)`` liest die Umgebung. Der Pin muss den Namen kennen."""

    class Probe(BaseSettings):
        model_config = SettingsConfigDict(env_file=None)
        legacy: str = Field(default="safe", alias="LEGACY_KEY")

    assert "LEGACY_KEY" in env_names("legacy", Probe.model_fields["legacy"])


def test_alias_path_and_unknown_override_fail_closed(monkeypatch, tmp_path) -> None:
    with pytest.raises(RuntimeError, match="AliasPath"):
        names_for_alias("nested", AliasPath("MY_NESTED_ENV"))
    monkeypatch.setitem(OVERRIDES, "not_a_field", "x")
    with pytest.raises(RuntimeError, match="not_a_field"):
        apply_test_env(monkeypatch, rules_file=str(tmp_path / "agent_rules.json"))


def test_collection_ignores_dotenv_and_poisoned_shell(tmp_path: Path) -> None:
    """Ein frischer Pytest importiert ``server.app`` erst nach der Isolation."""
    src = Path(__file__).resolve().parents[1] / "src"
    support = Path(__file__).resolve().parent / "_support"
    real_conftest = Path(__file__).resolve().parent / "conftest.py"
    (tmp_path / ".env").write_text(
        "\n".join([
            "AGENT_APPROVE_LIVE=1",
            "DISCORD_BOT_TOKEN=leak-token",
            "DATABASE_URL=sqlite:///leak.db",
            "HF_TOKEN=leak-token",
            "HTTP_PROXY=http://127.0.0.1:9",
        ]) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "conftest.py").write_text(
        textwrap.dedent(
            f"""
            import importlib.util
            import sys

            sys.path[:0] = [{str(src)!r}, {str(support)!r}]
            spec = importlib.util.spec_from_file_location(
                "kba_real_conftest", {str(real_conftest)!r},
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            def pytest_configure(config):
                module.pytest_configure(config)
            """
        ),
        encoding="utf-8",
    )
    (tmp_path / "test_probe.py").write_text(
        textwrap.dedent(
            """
            import os

            from kickbase_agent.config import get_settings
            from kickbase_agent.server.app import app

            def test_app_import_saw_isolated_settings():
                assert app.title
                got = get_settings()
                assert got.agent_approve_live is False
                assert got.agent_dry_run is True
                assert got.discord_bot_token == ""
                assert got.database_url == "sqlite:///:memory:"
                assert os.environ.get("HF_TOKEN") is None
                assert os.environ.get("HTTP_PROXY") is None
                assert "agent_approve_live" not in os.environ
                assert os.environ.get("PATH")
            """
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update({
        "AGENT_APPROVE_LIVE": "1",
        "agent_approve_live": "1",
        "DISCORD_BOT_TOKEN": "leak-token",
        "DATABASE_URL": "sqlite:///leak.db",
        "HF_TOKEN": "leak-token",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "KBA_LEARNINGS_PATH": "/tmp/foreign-learnings.md",
    })
    probe = tmp_path / "test_probe.py"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(probe)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
