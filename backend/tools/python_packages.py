"""Python libraries for python_run: an approved list, installs and Agent requests.

``pip install`` downloads code and runs it on this computer, and one wrong
letter in a package name can pull a look-alike package. So the system installs
only packages that are on the approved list: the bundles in
``manifests/_python_packages.json`` plus packages the owner adds on the Tool
page. Agents may *request* a package from that list. The owner installs it with
one click, or switches on auto-install, which lets the system install listed
packages without asking. Packages go into the backend's own Python environment
(the project ``.venv``), which is the interpreter python_run uses.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import importlib.util
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..agent_config_paths import get_agent_state_dir
from ..core.language import pick
from . import catalog

MANIFEST = Path(__file__).resolve().parent / "manifests" / "_python_packages.json"
SETTINGS_KEY = "_python_packages"
INSTALL_TIMEOUT_SECONDS = 900
LOG_LINES = 200
# A plain distribution name with an optional version range; never a URL, path or pip option.
_SPEC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}(\[[A-Za-z0-9,._-]+\])?(\s*(==|>=|<=|~=|!=|<|>)\s*[0-9][0-9A-Za-z.*+!-]*(\s*,\s*(==|>=|<=|~=|!=|<|>)\s*[0-9][0-9A-Za-z.*+!-]*)*)?$")

_jobs: dict[str, dict[str, Any]] = {}
_lock = asyncio.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", str(name or "").strip().lower())


def _bundles() -> list[dict[str, Any]]:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8")).get("bundles", [])
    except (OSError, json.JSONDecodeError):
        return []


def _settings() -> dict[str, Any]:
    return dict(catalog._read_settings().get(SETTINGS_KEY) or {})


def _save_settings(values: dict[str, Any]) -> None:
    data = catalog._read_settings()
    data[SETTINGS_KEY] = values
    catalog._write_settings(data)


def auto_install() -> bool:
    return bool(_settings().get("auto_install", False))


def set_auto_install(enabled: bool) -> None:
    values = _settings()
    values["auto_install"] = bool(enabled)
    _save_settings(values)


def split_spec(spec: str) -> tuple[str, str]:
    spec = str(spec or "").strip()
    if not _SPEC.match(spec):
        raise ValueError(pick(f"不是有效的包名：{spec}。只接受包名和可选的版本范围，比如 pandas 或 pandas>=2.2。",
                              f"Not a valid package: {spec}. Use a name with an optional version range, such as pandas or pandas>=2.2."))
    name = re.split(r"[\[<>=!~\s]", spec, maxsplit=1)[0]
    return name, spec


def _installed_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def approved() -> dict[str, dict[str, Any]]:
    """Normalised name -> package entry, for the bundles and the owner's additions."""
    items: dict[str, dict[str, Any]] = {}
    for bundle in _bundles():
        for package in bundle.get("packages", []):
            items[_normal(package["name"])] = {**package, "bundle": bundle["id"]}
    for spec in _settings().get("custom", []):
        try:
            name, spec = split_spec(spec)
        except ValueError:
            continue
        items.setdefault(_normal(name), {"name": name, "import": name.replace("-", "_"), "spec": spec, "bundle": "custom"})
    return items


def add_custom(spec: str) -> dict[str, Any]:
    name, spec = split_spec(spec)
    values = _settings()
    custom = [item for item in values.get("custom", []) if _normal(split_spec(item)[0]) != _normal(name)]
    custom.append(spec)
    values["custom"] = custom[-50:]
    _save_settings(values)
    return {"name": name, "spec": spec}


def remove_custom(name: str) -> None:
    values = _settings()
    values["custom"] = [item for item in values.get("custom", []) if _normal(split_spec(item)[0]) != _normal(name)]
    _save_settings(values)


def installed_libraries() -> list[str]:
    """Installed approved packages as 'name version', for the python_run description."""
    result = []
    for entry in approved().values():
        version = _installed_version(entry["name"])
        if version:
            result.append(f"{entry['import']} ({entry['name']} {version})" if entry["import"] != entry["name"] else f"{entry['name']} {version}")
    return result


def _requests_path() -> Path:
    return get_agent_state_dir() / "package_requests.json"


def pending_requests() -> list[dict[str, Any]]:
    try:
        items = json.loads(_requests_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = items if isinstance(items, list) else []
    # Drop requests whose packages are all installed by now.
    return [item for item in items if any(_installed_version(name) is None for name in item.get("packages", []))]


def _write_requests(items: list[dict[str, Any]]) -> None:
    path = _requests_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items[-30:], ensure_ascii=False, indent=2), encoding="utf-8")


def record_request(packages: list[str], reason: str, requested_by: str) -> dict[str, Any]:
    items = pending_requests()
    wanted = sorted({_normal(name) for name in packages})
    existing = next((item for item in items if sorted(_normal(name) for name in item["packages"]) == wanted), None)
    if existing:
        return existing
    item = {"request_id": uuid.uuid4().hex[:12], "packages": [approved()[name]["name"] for name in wanted],
            "reason": str(reason or "")[:300], "requested_by": requested_by, "requested_at": _now()}
    items.append(item)
    _write_requests(items)
    return item


def overview() -> dict[str, Any]:
    entries = approved()
    def describe(entry: dict[str, Any]) -> dict[str, Any]:
        about = entry.get("about")
        if isinstance(about, dict):
            about = pick(about.get("zh", ""), about.get("en", ""))
        return {"name": entry["name"], "import": entry["import"], "spec": entry["spec"], "about": about or "",
                "installed": _installed_version(entry["name"])}
    bundles = []
    for bundle in _bundles():
        bundles.append({"id": bundle["id"], "name": pick(bundle["name"]["zh"], bundle["name"]["en"]),
                        "description": pick(bundle["description"]["zh"], bundle["description"]["en"]),
                        "packages": [describe(entries[_normal(item["name"])]) for item in bundle.get("packages", [])]})
    custom = [describe(entry) for entry in entries.values() if entry["bundle"] == "custom"]
    return {"bundles": bundles, "custom": custom, "auto_install": auto_install(),
            "python": sys.executable, "requests": pending_requests(),
            "job": current_job()}


def current_job() -> dict[str, Any] | None:
    if not _jobs:
        return None
    job = max(_jobs.values(), key=lambda item: item["started_at"])
    return job_view(job["job_id"])


def job_view(job_id: str) -> dict[str, Any] | None:
    job = _jobs.get(job_id)
    if job is None:
        return None
    return {key: job[key] for key in ("job_id", "packages", "status", "started_at", "finished_at", "error", "installed")} | {
        "log": "\n".join(job["log"][-LOG_LINES:])}


def resolve(names: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Approved entries for the names asked for, and the names that are not approved."""
    entries = approved()
    known, unknown = [], []
    for raw in names or []:
        name = re.split(r"[\[<>=!~\s]", str(raw or "").strip(), maxsplit=1)[0]
        entry = entries.get(_normal(name))
        if entry is None:
            unknown.append(str(raw))
        elif entry not in known:
            known.append(entry)
    return known, unknown


async def _run_pip(specs: list[str], job: dict[str, Any]) -> int:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", *specs,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    assert process.stdout is not None
    async def read() -> None:
        async for line in process.stdout:
            job["log"].append(line.decode("utf-8", "replace").rstrip())
            del job["log"][:-LOG_LINES]
    try:
        await asyncio.wait_for(asyncio.gather(read(), process.wait()), timeout=INSTALL_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        process.kill()
        job["log"].append(f"Stopped after {INSTALL_TIMEOUT_SECONDS} seconds.")
        return -1
    return process.returncode or 0


def _validated(names: list[str]) -> list[dict[str, Any]]:
    entries, unknown = resolve(names)
    if unknown:
        raise ValueError(pick(f"这些包不在批准的清单里：{', '.join(unknown)}。先在 Tool 页面 → Python → 库 里添加。",
                              f"Not on the approved list: {', '.join(unknown)}. Add them on the Tool page under Python → Libraries first."))
    if not entries:
        raise ValueError(pick("没有要安装的包。", "No packages to install."))
    if _lock.locked() or any(job["status"] == "running" for job in _jobs.values()):
        raise RuntimeError(pick("已经有一个安装在进行，等它结束再试。", "Another install is running; try again when it finishes."))
    return entries


def _new_job(entries: list[dict[str, Any]], requested_by: str) -> dict[str, Any]:
    job = {"job_id": uuid.uuid4().hex[:12], "packages": [entry["name"] for entry in entries], "status": "running",
           "started_at": _now(), "finished_at": None, "error": "", "installed": {}, "log": [], "requested_by": requested_by}
    _jobs[job["job_id"]] = job
    return job


async def _execute(job: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    async with _lock:
        try:
            code = await _run_pip([entry["spec"] for entry in entries], job)
        except Exception as exc:  # noqa: BLE001 - reported on the job
            code = -1
            job["log"].append(f"{type(exc).__name__}: {exc}")
        importlib.invalidate_caches()
        job["installed"] = {entry["name"]: _installed_version(entry["name"]) for entry in entries}
        job["finished_at"] = _now()
        if code == 0 and all(job["installed"].values()):
            job["status"] = "succeeded"
            _write_requests(pending_requests())
        else:
            job["status"] = "failed"
            job["error"] = pick("安装没有成功，看下面的日志。", "The install did not succeed; see the log below.")
    return job_view(job["job_id"]) or {}


async def install(names: list[str], *, requested_by: str = "owner") -> dict[str, Any]:
    """Install approved packages and wait for pip. One install runs at a time."""
    entries = _validated(names)
    return await _execute(_new_job(entries, requested_by), entries)


def start_install(names: list[str], *, requested_by: str = "owner") -> dict[str, Any]:
    """Validate now and run pip in the background; returns the job to poll."""
    entries = _validated(names)
    job = _new_job(entries, requested_by)
    asyncio.get_running_loop().create_task(_execute(job, entries))
    return job_view(job["job_id"]) or {}


# Deliverable file types that need a library python_run does not have by default.
DELIVERABLE_LIBRARIES = {".pdf": "reportlab", ".docx": "python-docx", ".pptx": "python-pptx", ".png": "matplotlib", ".jpg": "matplotlib",
                         ".jpeg": "matplotlib", ".svg": "matplotlib"}


def missing_for_deliverables(files: list[str]) -> dict[str, list[str]]:
    """Approved package -> deliverable files that need it, for packages not installed."""
    entries = approved()
    needed: dict[str, list[str]] = {}
    for file in files:
        suffix = Path(str(file)).suffix.lower()
        package = DELIVERABLE_LIBRARIES.get(suffix)
        entry = entries.get(_normal(package or ""))
        if entry and _installed_version(entry["name"]) is None:
            needed.setdefault(entry["name"], []).append(str(file))
    return needed


REQUEST_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "packages": {"type": "array", "items": {"type": "string"}, "description": "Package names, such as [\"pandas\", \"statsmodels\"]."},
        "reason": {"type": "string", "description": "One sentence on why the task needs them."},
    },
    "required": ["packages", "reason"],
    "additionalProperties": False,
}


def request_tool_description() -> str:
    names = ", ".join(sorted(entry["name"] for entry in approved().values())) or "none"
    mode = ("Listed packages are installed right away (this takes a minute or two)." if auto_install()
            else "The user approves the install; tell them a request is waiting and continue with what is available.")
    return ("Ask for Python libraries that python_run needs but are not installed. Only these packages can be requested: "
            f"{names}. {mode} Never install with pip from python_run.")


def register_request_tool(manager: Any, requested_by: str, on_request: Any = None) -> None:
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        names = [str(item) for item in (args.get("packages") or [])][:10]
        entries, unknown = resolve(names)
        result: dict[str, Any] = {}
        if unknown:
            result["not_allowed"] = unknown
            result["note"] = "These are not on the approved list. Only the user can add packages, on the Tool page (Python → Libraries)."
        missing = [entry for entry in entries if _installed_version(entry["name"]) is None]
        result["already_installed"] = [f"{entry['name']} {_installed_version(entry['name'])}" for entry in entries if entry not in missing]
        if not missing:
            return result
        if auto_install():
            job = await install([entry["name"] for entry in missing], requested_by=requested_by)
            result["install"] = {"status": job.get("status"), "installed": job.get("installed"),
                                 "log_tail": "\n".join(str(job.get("log", "")).splitlines()[-8:])}
            return result
        request = record_request([entry["name"] for entry in missing], str(args.get("reason") or ""), requested_by)
        if on_request:
            on_request(request)
        result["waiting_for_user"] = request["packages"]
        result["note"] = ("Install request recorded. The user approves it with the Install button in the chat or on the Tool page. "
                          "Until then, use the standard library or tell the user what is blocked.")
        return result

    manager.register("request_python_packages", request_tool_description(), REQUEST_TOOL_SCHEMA, handler)
