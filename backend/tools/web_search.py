"""web_search: one search tool for the Main Agent and Specialists.

The provider is chosen on the Tool page (Built-in tools → Web search); Agents
only ever see ``web_search(query)``. Results come back as short snippets so a
small local model can read them.
"""
from __future__ import annotations

from typing import Any

import httpx

import re

from ..core.language import user_location
from . import catalog, credentials

GROUP_ID = "web_search"
SCHEMA_PARAMETERS = {
    "type": "object",
    "properties": {"query": {"type": "string", "description": "What to search for, including the place, date or product when it matters."}},
    "required": ["query"],
    "additionalProperties": False,
}


def model_description() -> str:
    text = catalog.group_config(GROUP_ID)["model_description"]
    place = user_location()
    if place:
        text += f" The user's location (from Settings) is {place}: use it when they ask about local things (weather, opening hours, events) without naming a place."
    else:
        text += " The user's location is not set: when they ask about local things without naming a place, ask where they are first."
    return text


def _compact_answer_box(box: Any) -> dict[str, Any] | None:
    if not isinstance(box, dict):
        return None
    keep = ("type", "title", "answer", "snippet", "result", "location", "date", "temperature", "unit",
            "weather", "precipitation", "humidity", "wind", "exchange_rate", "from", "to", "price", "currency")
    compact = {key: box[key] for key in keep if key in box and not isinstance(box[key], (dict, list))}
    forecast = box.get("forecast")
    if isinstance(forecast, list):
        compact["forecast"] = [
            {key: day.get(key) for key in ("day", "weather", "temperature", "precipitation") if isinstance(day, dict) and key in day}
            for day in forecast[:5]
        ]
    return compact or None


async def _serpapi(query: str, key: str, max_results: int) -> dict[str, Any]:
    params = {"engine": "google", "q": query, "api_key": key, "num": max_results,
              # Result language follows the query, not the interface.
              "hl": "zh-cn" if re.search(r"[\u4e00-\u9fff]", query) else "en"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0), trust_env=True) as client:
        response = await client.get("https://serpapi.com/search.json", params=params)
    if response.status_code in (401, 403):
        raise PermissionError("SerpApi rejected the key (HTTP %s). Check it under Keys & connections." % response.status_code)
    if response.status_code == 429:
        raise RuntimeError("SerpApi search limit reached for now (HTTP 429). The free plan has 250 searches a month.")
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise RuntimeError(f"SerpApi: {payload['error']}")
    results = []
    for item in (payload.get("organic_results") or [])[:max_results]:
        results.append({key: item.get(key) for key in ("title", "snippet", "link", "date") if item.get(key)})
    return {"answer_box": _compact_answer_box(payload.get("answer_box")), "results": results}


PROVIDERS = {"serpapi": _serpapi}


async def run_web_search(query: str) -> dict[str, Any]:
    """Run one search with the configured provider. Raises when not ready."""
    query = str(query or "").strip()
    if not query:
        raise ValueError("A search query is required.")
    if len(query) > 400:
        raise ValueError("The search query is limited to 400 characters.")
    status, problems = catalog.group_status(GROUP_ID)
    if status != "ready":
        raise RuntimeError("Web search is not available: " + " ".join(problems))
    config = catalog.group_config(GROUP_ID)
    provider_id = config["provider"]
    manifest = catalog.manifest(GROUP_ID) or {}
    provider = next((item for item in manifest.get("providers", []) if item["id"] == provider_id), {})
    key = credentials.resolve(provider.get("credential", ""))[0] if provider.get("credential") else ""
    max_results = int(config["settings"].get("max_results") or 5)
    try:
        found = await PROVIDERS[provider_id](query, key, max_results)
    except httpx.HTTPError as exc:
        raise RuntimeError(credentials.redact(f"Search request failed: {exc}", [key])) from None
    except (PermissionError, RuntimeError, ValueError) as exc:
        raise type(exc)(credentials.redact(str(exc), [key])) from None
    except Exception as exc:  # noqa: BLE001 - provider messages are shown to the model and the user
        raise RuntimeError(credentials.redact(f"Search failed: {exc}", [key])) from None
    result = {"query": query, "provider": provider_id, **found}
    if not result.get("answer_box"):
        result.pop("answer_box", None)
    if not found.get("results") and not found.get("answer_box"):
        result["note"] = "No results were found. Try other words, or say so to the user."
    return result


def format_results(result: dict[str, Any]) -> str:
    """Plain text for the /search command."""
    lines = []
    box = result.get("answer_box")
    if box:
        lines.append(" · ".join(f"{key}: {value}" for key, value in box.items() if key != "forecast"))
    for index, item in enumerate(result.get("results") or [], start=1):
        lines.append(f"{index}. {item.get('title', '')}\n{item.get('snippet', '')}\n{item.get('link', '')}".strip())
    return "\n\n".join(lines) or result.get("note", "No results were found.")


def register_web_search(manager: Any) -> bool:
    """Register web_search on a ToolManager when the group is ready."""
    if not catalog.is_ready(GROUP_ID) or "web_search" in getattr(manager, "names", lambda: [])():
        return False

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        return await run_web_search(str(args.get("query", "")))

    manager.register("web_search", model_description(), SCHEMA_PARAMETERS, handler)
    return True
