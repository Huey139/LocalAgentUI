"""User settings: display language, time zone, location and the QA dispute mode.

Display language decides everything the user reads: system messages and model output.

One setting (Settings → Language) decides the language of chat notices, cards,
button labels the backend sends, and what the models write (answers, task names,
QA findings). Prompts themselves stay in English; each model call only gets a
short "write in <language>" layer.

Setting values:
    "system"  follow the computer's language (default)
    "zh-CN"   Simplified Chinese
    "en"      English

"system" resolves in this order: the language the browser reported (the UI
sends navigator.language on load, which follows the macOS language), then the
backend's own locale (LANG / LC_* or macOS AppleLanguages), then the
language of the text at hand, then English.

Changing the setting only affects new content; stored messages are never rewritten.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..agent_config_paths import get_agent_state_dir

SETTING_VALUES = ("system", "zh-CN", "en")
LANGUAGES = {
    "zh-CN": {"label": "简体中文", "prompt_name": "Simplified Chinese (简体中文)", "short": "zh"},
    "en": {"label": "English", "prompt_name": "English", "short": "en"},
}
_CJK_RE = re.compile(r"[㐀-䶿一-鿿]")
_lock = threading.Lock()


def settings_path() -> Path:
    return get_agent_state_dir() / "ui_settings.json"


def normalize_language(value: Any) -> str | None:
    """Map a browser/OS tag ("zh-Hans-CN", "zh_CN.UTF-8", "en-US") to "zh-CN" or "en"."""
    tag = str(value or "").strip().replace("_", "-").lower()
    if not tag or tag in {"c", "posix"} or tag.startswith(("c.", "posix.")):
        return None
    if tag.startswith("zh"):
        return "zh-CN"
    if re.match(r"^[a-z]{2,3}(?:-|\.|$)", tag):
        # Any other real language: the UI only exists in Chinese and English.
        return "en"
    return None


def _read() -> dict[str, Any]:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write(data: dict[str, Any]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _os_language() -> str | None:
    """The backend process's own idea of the computer's language."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        found = normalize_language(os.environ.get(name))
        if found:
            return found
    return _macos_language()


@lru_cache(maxsize=1)
def _macos_language() -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        result = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'"?([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*)"?', result.stdout or "")
    return normalize_language(match.group(1)) if match else None


def get_settings() -> dict[str, Any]:
    data = _read()
    setting = data.get("language") if data.get("language") in SETTING_VALUES else "system"
    system_language = normalize_language(data.get("system_language")) or _os_language()
    effective = setting if setting != "system" else (system_language or "en")
    return {
        "language": setting,
        "system_language": system_language,
        "effective_language": effective,
        "qa_dispute_mode": data.get("qa_dispute_mode") if data.get("qa_dispute_mode") in QA_DISPUTE_MODES else "main_agent",
        "timezone": data.get("timezone") if _valid_zone(data.get("timezone")) else "system",
        "system_timezone": _valid_zone(data.get("system_timezone")) or _backend_zone(),
        "effective_timezone": effective_timezone(data),
        "location": str(data.get("location") or "")[:MAX_LOCATION_CHARS],
        "options": [{"value": "system", "label": "跟随系统 / System"},
                    *({"value": key, "label": value["label"]} for key, value in LANGUAGES.items())],
    }


QA_DISPUTE_MODES = ("main_agent", "ask_me")
MAX_LOCATION_CHARS = 120


# --- Time zone and location ---------------------------------------------------
# Times are stored in UTC. The user's time zone decides how they are shown and what
# "now" means for the Main Agent. It follows the computer by default (the browser
# reports Intl's zone on load; the backend's own zone is the fallback) and can be
# set explicitly, e.g. when the Mac's clock zone is not where the user is.
# Location is optional and only what the user types (no IP or GPS lookup). It is
# given to the Main Agent for requests that depend on place (weather, local news).

def _valid_zone(name: Any) -> str | None:
    value = str(name or "").strip()
    if not value or len(value) > 64:
        return None
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(value)
        return value
    except Exception:
        return None


def _backend_zone() -> str | None:
    found = _valid_zone(os.environ.get("TZ"))
    if found:
        return found
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return _valid_zone(target.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    return None


def effective_timezone(data: dict[str, Any] | None = None) -> str | None:
    data = _read() if data is None else data
    explicit = data.get("timezone")
    if explicit and explicit != "system":
        return _valid_zone(explicit)
    return _valid_zone(data.get("system_timezone")) or _backend_zone()


def local_now():
    """The current time in the user's time zone (the backend's own zone if none is known)."""
    from datetime import datetime
    zone = effective_timezone()
    if zone:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(zone))
    return datetime.now().astimezone()


def user_location() -> str:
    return str(_read().get("location") or "").strip()[:MAX_LOCATION_CHARS]


def qa_dispute_mode() -> str:
    """Who settles a QA/Specialist disagreement first: the Main Agent (default) or the user."""
    value = _read().get("qa_dispute_mode")
    return value if value in QA_DISPUTE_MODES else "main_agent"


def update_settings(*, language: Any = None, system_language: Any = None, qa_dispute_mode: Any = None,
                    timezone: Any = None, system_timezone: Any = None, location: Any = None) -> dict[str, Any]:
    with _lock:
        data = _read()
        if timezone is not None:
            if timezone != "system" and not _valid_zone(timezone):
                raise ValueError(f"Unknown time zone: {timezone}")
            data["timezone"] = timezone
        if system_timezone is not None and _valid_zone(system_timezone):
            data["system_timezone"] = _valid_zone(system_timezone)
        if location is not None:
            data["location"] = " ".join(str(location).split())[:MAX_LOCATION_CHARS]
        if qa_dispute_mode is not None:
            if qa_dispute_mode not in QA_DISPUTE_MODES:
                raise ValueError(f"qa_dispute_mode must be one of {', '.join(QA_DISPUTE_MODES)}")
            data["qa_dispute_mode"] = qa_dispute_mode
        if language is not None:
            if language not in SETTING_VALUES:
                raise ValueError(f"language must be one of {', '.join(SETTING_VALUES)}")
            data["language"] = language
        if system_language is not None:
            normalized = normalize_language(system_language)
            if normalized:
                data["system_language"] = normalized
        _write(data)
    return get_settings()


def current_language(text_hint: str | None = None, *, fallback: str | None = None) -> str:
    """"zh" or "en": the language for new user-visible content.

    V2.22.7.0: Settings → Language decides, and English is the default. "Follow system"
    uses the language the browser reported (or the backend locale). The language of
    the user's message or of a project's name no longer switches it: that made one
    screen mix English notices with Chinese replies. text_hint and fallback are kept
    so existing callers keep working, and are ignored.
    """
    data = _read()
    setting = data.get("language") if data.get("language") in SETTING_VALUES else "system"
    if setting != "system":
        return LANGUAGES[setting]["short"]
    resolved = normalize_language(data.get("system_language")) or _os_language()
    if resolved:
        return LANGUAGES[resolved]["short"]
    return "en"


def is_zh(text_hint: str | None = None) -> bool:
    return current_language(text_hint) == "zh"


def pick(zh: str, en: str, text_hint: str | None = None) -> str:
    return zh if is_zh(text_hint) else en


def output_language_layer(text_hint: str | None = None) -> str:
    """The prompt layer that sets the language of everything a model writes for the user."""
    name = LANGUAGES["zh-CN" if is_zh(text_hint) else "en"]["prompt_name"]
    # V2.22.9.2: "all text meant for the user" also covered files made from the user's material, so English
    # OCR text came back as a Chinese Word document nobody asked to translate. Source content now keeps its
    # language; translating is a step the user asks for, done when the output is produced.
    return (
        "# Output Language\n"
        f"Write your own words for the user in {name}: replies and questions, explanations and summaries, headings "
        "and labels, project and task names, task descriptions, completion criteria and QA findings. "
        f"Do not mix languages in your own words: apart from proper nouns, product and model names, Agent and tool "
        f"names, code and the content quoted below, every sentence, heading and label you write is in {name}. "
        "Content taken from a source keeps the language it is written in: attached files, recognised text (OCR), "
        "documents, tables, web pages and data. Show and quote it as it is, and write files made from it "
        "(documents, sheets, slides) in that language, headings and labels included. Translate source content "
        "only when the user asks for a translation or names the language of the output. "
        "Never translate: file names, paths, code, commands, identifiers, tool names, JSON keys, "
        "error messages you quote, data values, or requirement text quoted from the user."
    )
