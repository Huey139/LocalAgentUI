"""Shared test setup.

Display language: tests must not depend on the developer's computer. The
language setting file is redirected to a temp folder and the backend locale is
ignored, so "system" falls back to the language of the text at hand, which is
what the existing tests expect. Tool settings and credentials are redirected
the same way, and SERPAPI_API_KEY is cleared. Tests that need a fixed language call
backend.core.language.update_settings(language=...).
"""
import os

# V2.22.4.1: tests must never reach the developer's real Ollama. On a machine where it runs,
# tests that were not mocked loaded the 4B model (preloads, /api/ps polling, inference) and
# froze the machine for minutes. Every model URL in the backend is read from OLLAMA_BASE_URL;
# point it at a closed port before any backend module is imported.
os.environ["OLLAMA_BASE_URL"] = os.environ.get("LOCAL_AGENT_TEST_OLLAMA_URL", "http://127.0.0.1:9/v1")

# V2.22.8.0: tests must never write into the developer's real workspace or database. Before, every
# run left project folders in ~/AgentWorkspace/.agent_state/project_prompts (1,165 of them by
# 2026-12-21). The workspace, the database and the OCR cache now live in one temp folder per run;
# tests that need their own still patch them as before.
import atexit  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

_TEST_ROOT = tempfile.mkdtemp(prefix="local-agent-tests-")
os.environ["AGENT_WORKSPACE"] = os.path.join(_TEST_ROOT, "AgentWorkspace")
os.environ["LOCAL_AGENT_DB_PATH"] = os.path.join(_TEST_ROOT, "local_agent.db")
atexit.register(shutil.rmtree, _TEST_ROOT, True)

import pytest  # noqa: E402

from backend.core import language
from backend.tools import catalog as tool_catalog
from backend.tools import credentials as tool_credentials
from backend.tools import python_packages


@pytest.fixture(autouse=True)
def _isolated_language_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(language, "settings_path", lambda: tmp_path / "ui_settings.json")
    monkeypatch.setattr(language, "_os_language", lambda: None)
    monkeypatch.setattr(language, "_backend_zone", lambda: None)
    # Tool settings and keys: never the developer's own files or .env key.
    monkeypatch.setattr(tool_catalog, "settings_path", lambda: tmp_path / "tool_settings.json")
    monkeypatch.setattr(tool_credentials, "secrets_path", lambda: tmp_path / "secrets.json")
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.setattr(python_packages, "_requests_path", lambda: tmp_path / "package_requests.json")
    python_packages._jobs.clear()
    yield


@pytest.fixture(autouse=True)
def _quick_project_fast_path(monkeypatch, request):
    """V2.22.2.0 turned the keyword fast path off by default (the Main Agent understands
    every project request). Most older tests use it as a model-free way to get a card;
    tests of the new default mark themselves with @pytest.mark.model_first."""
    if request.node.get_closest_marker("model_first") is None:
        monkeypatch.setenv("LOCAL_AGENT_QUICK_PROJECT_FAST_PATH", "1")


def pytest_configure(config):
    config.addinivalue_line("markers", "model_first: run with the V2.22.2.0 default (no keyword fast path)")
    config.addinivalue_line("markers", "zh_ui: the user chose Chinese in Settings → Language")


@pytest.fixture(autouse=True)
def _no_model_retry_waits(monkeypatch):
    """V2.22.5.3: transient model errors are retried after 3 s and 10 s; tests that reach the closed
    test port must not wait for that."""
    from backend.core import ollama_native
    monkeypatch.setattr(ollama_native, "TRANSIENT_RETRY_DELAYS", (0.0, 0.0))


@pytest.fixture(autouse=True)
def _zh_ui_setting(request, monkeypatch):
    """V2.22.7.0: English is the default; tests that check Chinese text set the language as a user would."""
    if request.node.get_closest_marker("zh_ui") is None:
        return
    from backend.core import language
    original = language._read

    def read_with_chinese():
        data = dict(original())
        if data.get("language") in (None, "system"):
            data["language"] = "zh-CN"
        return data

    monkeypatch.setattr(language, "_read", read_with_chinese)
