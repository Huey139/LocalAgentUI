"""python_run may only use the folders the file tools may use."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.tools import python_sandbox
from backend.tools.python_tools import run_python_in_project


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "secret").mkdir(parents=True)
    (home / "secret" / "key.txt").write_text("TOP SECRET")
    workspace = home / "AgentWorkspace"
    (workspace / ".agent_state").mkdir(parents=True)
    (workspace / ".agent_state" / "chats.json").write_text("[]")
    other = workspace / "workspaces" / "other-project" / "artifacts"
    other.mkdir(parents=True)
    (other / "shared.csv").write_text("a\n1\n")
    repo = home / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".env").write_text("TOKEN=x")
    (repo / "notes.txt").write_text("project notes")
    (workspace / ".agent_state" / "project_permissions.json").write_text(
        json.dumps({"project_root": str(repo), "read_enabled": True, "write_enabled": False}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return {"workspace": workspace, "home": home, "repo": repo}


def _run(ws, code):
    return run_python_in_project(ws["workspace"], "project-0001", code)


def test_normal_work_in_the_project_folder_is_unaffected(ws):
    result = _run(ws, "import csv, json, openpyxl\nfrom openpyxl import Workbook\n"
                      "wb = Workbook(); wb.active.append(['a']); wb.save('r.xlsx')\n"
                      "open('out.csv','w').write('x\\n1\\n'); import os; os.makedirs('sub', exist_ok=True)\n"
                      "open('sub/n.txt','w').write('ok'); os.rename('sub/n.txt','sub/m.txt'); os.remove('sub/m.txt')\n"
                      "import tempfile; open(tempfile.mktemp(),'w').write('t')\n"
                      "print(open('../../other-project/artifacts/shared.csv').read().strip(), open(%r).read())" % str(ws["repo"] / "notes.txt"))
    assert result["success"], result["stderr"]
    assert "a\n1 project notes" in result["stdout"]
    assert {"r.xlsx", "out.csv"} <= set(result["files_written"])


@pytest.mark.parametrize("code, fragment", [
    ("open(%(other)r,'w').write('x')", "may not write to"),
    ("open(%(repo_notes)r,'a').write('x')", "may not write to"),           # Project Permissions: write off
    ("print(open(%(secret)r).read())", "may not read"),
    ("print(open(%(chats)r).read())", "may not read"),
    ("print(open(%(env)r).read())", "may not read"),
    ("import os; print(os.listdir(%(home_secret)r))", "may not read"),
    ("import os; os.remove(%(other)r)", "may not write to"),
    ("import subprocess; subprocess.run(['ls'])", "may not start other programs"),
    ("import os; os.system('ls')", "may not start other programs"),
    ("import shutil; shutil.rmtree(%(other_dir)r)", "may not write to"),
])
def test_forbidden_access_is_refused_with_an_actionable_message(ws, code, fragment):
    values = {
        "other": str(ws["workspace"] / "workspaces" / "other-project" / "artifacts" / "shared.csv"),
        "other_dir": str(ws["workspace"] / "workspaces" / "other-project"),
        "repo_notes": str(ws["repo"] / "notes.txt"),
        "secret": str(ws["home"] / "secret" / "key.txt"),
        "home_secret": str(ws["home"] / "secret"),
        "chats": str(ws["workspace"] / ".agent_state" / "chats.json"),
        "env": str(ws["repo"] / ".env"),
    }
    result = _run(ws, code % values)
    assert result["success"] is False
    assert fragment in result["stderr"] and "PermissionError" in result["stderr"]
    assert "not allowed to use" in result["note"] or "Do not write project ids" in result["note"]
    assert (ws["workspace"] / "workspaces" / "other-project" / "artifacts" / "shared.csv").read_text() == "a\n1\n"


def test_secrets_are_not_passed_to_the_script(ws, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    result = _run(ws, "import os; print(os.environ.get('OPENAI_API_KEY'), os.environ['HOME'] != %r)" % str(ws["home"]))
    assert result["stdout"].strip() == "None True"


def test_switch_off_restores_the_old_behaviour(ws, monkeypatch):
    monkeypatch.setenv("LOCAL_AGENT_PYTHON_SANDBOX", "off")
    result = _run(ws, "print(open(%r).read())" % str(ws["home"] / "secret" / "key.txt"))
    assert result["success"] and "TOP SECRET" in result["stdout"]


def test_macos_profile_mirrors_the_policy(ws, tmp_path):
    policy = python_sandbox.build_policy(ws["workspace"], ws["workspace"] / "workspaces" / "project-0001", tmp_path / "t")
    profile = python_sandbox.sandbox_profile(policy)
    assert '(deny file-write* (subpath "/"))' in profile
    assert f'(subpath "{Path(ws["workspace"]).resolve() / "workspaces" / "project-0001"}")' in profile
    assert profile.rstrip().endswith(f'(deny file-read* file-write* (subpath "{(ws["workspace"] / ".agent_state").resolve()}"))')
    assert str(ws["repo"].resolve()) not in profile.split("(allow file-write*")[1].split("\n")[0]  # write switch off
