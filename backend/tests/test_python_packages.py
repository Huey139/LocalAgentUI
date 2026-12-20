"""V2.19 Python libraries: approved list, installs, Agent requests, python_run hints."""
from __future__ import annotations

import asyncio

import pytest

from backend.core import language
from backend.tools import python_packages as packages
from backend.tools.tool_manager import ToolManager


@pytest.fixture
def fake_env(monkeypatch):
    """Pretend nothing is installed and pip always succeeds."""
    installed: dict[str, str] = {}
    calls: list[list[str]] = []
    monkeypatch.setattr(packages, "_installed_version", lambda name: installed.get(packages._normal(name)))

    async def fake_pip(specs, job):
        calls.append(list(specs))
        for spec in specs:
            installed[packages._normal(packages.split_spec(spec)[0])] = "9.9.9"
        job["log"].append("Successfully installed")
        return 0
    monkeypatch.setattr(packages, "_run_pip", fake_pip)
    return installed, calls


def test_approved_list_has_analysis_and_document_bundles():
    names = {entry["name"] for entry in packages.approved().values()}
    assert {"pandas", "numpy", "statsmodels", "scikit-learn", "matplotlib", "pypdf"} <= names
    assert packages.approved()["scikit-learn"]["import"] == "sklearn"


@pytest.mark.parametrize("bad", ["--index-url http://evil", "git+https://x/y.git", "../local", "pandas; rm -rf /",
                                 "https://example.com/p.whl", "pandas==", ""])
def test_only_plain_names_with_versions_are_accepted(bad):
    with pytest.raises(ValueError):
        packages.split_spec(bad)


def test_owner_can_add_and_remove_a_package():
    packages.add_custom("prophet>=1.1")
    assert packages.approved()["prophet"]["spec"] == "prophet>=1.1"
    packages.remove_custom("prophet")
    assert "prophet" not in packages.approved()


def test_install_runs_pip_with_the_approved_specs(fake_env):
    installed, calls = fake_env
    job = asyncio.run(packages.install(["statsmodels", "pandas"]))
    assert job["status"] == "succeeded"
    assert calls == [["statsmodels>=0.14,<1", "pandas>=2.2,<4"]]
    assert job["installed"] == {"statsmodels": "9.9.9", "pandas": "9.9.9"}


def test_install_refuses_packages_outside_the_list(fake_env):
    _, calls = fake_env
    with pytest.raises(ValueError):
        asyncio.run(packages.install(["requestz"]))
    assert calls == []


def test_failed_pip_marks_the_job_failed(monkeypatch):
    monkeypatch.setattr(packages, "_installed_version", lambda name: None)

    async def failing(specs, job):
        job["log"].append("ERROR: No matching distribution")
        return 1
    monkeypatch.setattr(packages, "_run_pip", failing)
    job = asyncio.run(packages.install(["pandas"]))
    assert job["status"] == "failed" and "No matching distribution" in job["log"]


def _request_handler(on_request=None):
    manager = ToolManager()
    packages.register_request_tool(manager, requested_by="Data Analyst", on_request=on_request)
    return manager


def test_agent_request_waits_for_the_owner_by_default(fake_env):
    _, calls = fake_env
    seen = []
    manager = _request_handler(seen.append)
    result = asyncio.run(manager.execute_async_result("request_python_packages", {"packages": ["statsmodels", "leftpad"], "reason": "OLS regression"}))
    payload = result.get("result", result)
    assert payload["waiting_for_user"] == ["statsmodels"] and payload["not_allowed"] == ["leftpad"]
    assert calls == [] and seen and seen[0]["packages"] == ["statsmodels"]
    assert packages.pending_requests()[0]["requested_by"] == "Data Analyst"


def test_agent_request_installs_directly_with_auto_install(fake_env):
    installed, calls = fake_env
    packages.set_auto_install(True)
    manager = _request_handler()
    result = asyncio.run(manager.execute_async_result("request_python_packages", {"packages": ["statsmodels"], "reason": "regression"}))
    payload = result.get("result", result)
    assert payload["install"]["status"] == "succeeded" and calls == [["statsmodels>=0.14,<1"]]
    assert packages.pending_requests() == []


def test_requests_disappear_once_installed(fake_env):
    installed, _ = fake_env
    packages.record_request(["pandas"], "tables", "QA Agent")
    assert packages.pending_requests()
    installed["pandas"] = "3.0.0"
    assert packages.pending_requests() == []


def test_python_run_description_lists_installed_libraries(monkeypatch, tmp_path):
    from backend.tools import python_tools
    monkeypatch.setattr(packages, "installed_libraries", lambda: ["pandas 3.0.0", "sklearn (scikit-learn 1.5.0)"])
    manager = ToolManager()
    python_tools.register_python_tools(manager, tmp_path, "project-0001")
    description = manager.schemas()[0]["function"]["description"]
    assert "pandas 3.0.0" in description and "request_python_packages" in description


def test_missing_module_error_points_to_the_request_tool(monkeypatch, tmp_path):
    from backend.tools import python_tools
    monkeypatch.setattr(python_tools.python_sandbox, "enabled", lambda: False)
    (tmp_path / "workspaces" / "project-0001" / "artifacts").mkdir(parents=True)
    result = python_tools.run_python_in_project(tmp_path, "project-0001", "import statsmodels_not_real_pkg")
    assert "not on the approved list" in result["note"]
    monkeypatch.setattr(packages, "_settings", lambda: {"custom": ["fakepkg-xyz"]})
    result = python_tools.run_python_in_project(tmp_path, "project-0001", "import fakepkg_xyz")
    assert "request_python_packages" in result["note"]


def test_package_endpoints(monkeypatch, fake_env):
    from fastapi.testclient import TestClient
    from backend import main
    language.update_settings(language="en")
    client = TestClient(main.app)
    data = client.get("/api/python-packages").json()
    assert data["auto_install"] is False and data["bundles"][0]["id"] == "analysis"
    assert client.post("/api/python-packages/install", json={"packages": ["evil-pkg"]}).status_code == 400
    assert client.post("/api/python-packages/custom", json={"spec": "--extra-index-url x"}).status_code == 400
    assert client.put("/api/python-packages/settings", json={"auto_install": True}).json()["auto_install"] is True
    packages.record_request(["statsmodels"], "regression", "Data Analyst")
    catalog = client.get("/api/tool-catalog").json()
    assert any(item["kind"] == "packages" for item in catalog["setup_needed"])
    python_group = next(group for group in catalog["builtin"] if group["group_id"] == "python")
    assert "statsmodels" in python_group["libraries_missing"]
