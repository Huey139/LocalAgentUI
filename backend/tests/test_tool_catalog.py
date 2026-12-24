"""V2.18 tool framework: credentials, built-in groups, Capability status, web_search, API tools."""
from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

import httpx
import pytest

from backend.capability_catalog import (
    get_assignable_capability_ids,
    list_system_capabilities,
    normalize_capabilities,
    resolve_agent_tool_permissions,
)
from backend.core import language
from backend.tools import catalog, credentials, web_search
from backend.tools.tool_registry import ToolRegistry


def _capability(capability_id):
    return next(item for item in list_system_capabilities() if item["capability_id"] == capability_id)


# --- credentials -----------------------------------------------------------

def test_credential_is_stored_owner_only_and_never_returned_whole():
    item = credentials.save("serpapi", value="abcd1234efgh5678")
    assert item["configured"] and item["source"] == "page" and item["masked"] == "…5678"
    assert "abcd1234efgh5678" not in str(credentials.list_credentials())
    mode = stat.S_IMODE(os.stat(credentials.secrets_path()).st_mode)
    assert mode == 0o600
    assert credentials.resolve("serpapi") == ("abcd1234efgh5678", "page")


def test_env_value_wins_over_page_value(monkeypatch):
    credentials.save("serpapi", value="page-value-123456")
    monkeypatch.setenv("SERPAPI_API_KEY", "env-value-abcdef")
    assert credentials.resolve("serpapi") == ("env-value-abcdef", "env")
    assert credentials.describe("serpapi")["source"] == "env"


def test_custom_credential_needs_value_and_can_be_deleted():
    with pytest.raises(ValueError):
        credentials.save("openweather")
    with pytest.raises(ValueError):
        credentials.save("Bad ID", value="x" * 10)
    credentials.save("openweather", value="weather-key-0001", name="OpenWeather", credential_type="api_key")
    assert credentials.describe("openweather")["name"] == "OpenWeather"
    credentials.delete("openweather")
    assert credentials.describe("openweather") is None


def test_redact_replaces_every_configured_secret():
    credentials.save("serpapi", value="super-secret-key-42")
    assert credentials.redact("GET https://x/?api_key=super-secret-key-42 failed") == "GET https://x/?api_key=*** failed"


# --- built-in groups and Capabilities ---------------------------------------

def test_web_search_needs_a_key_then_becomes_ready():
    language.update_settings(language="en")
    status, problems = catalog.group_status("web_search")
    assert status == "needs_setup" and "SerpApi key" in problems[0]
    assert _capability("web_search")["status"] == "needs_setup"
    assert "web_search" in catalog.blocked_permissions()
    credentials.save("serpapi", value="k" * 32)
    assert catalog.group_status("web_search") == ("ready", [])
    capability = _capability("web_search")
    assert capability["status"] == "available" and capability["grants_tools"] == ["web_search"]
    assert "web_search" in resolve_agent_tool_permissions(["web_search"])["effective_tools"]


def test_disabled_group_blocks_its_tools_even_when_assigned():
    catalog.update_group("python", {"enabled": False})
    assert catalog.group_status("python")[0] == "disabled"
    assert _capability("python_execution")["status"] == "disabled"
    result = resolve_agent_tool_permissions(["python_execution"], ["python_run"])
    assert "python_run" not in result["effective_tools"] and "python_run" in result["unavailable_tools"]
    catalog.update_group("python", {"enabled": True})
    assert "python_run" in resolve_agent_tool_permissions(["python_execution"])["effective_tools"]


def test_baseline_group_cannot_be_disabled_and_settings_are_validated():
    with pytest.raises(ValueError):
        catalog.update_group("file_read", {"enabled": False})
    with pytest.raises(ValueError):
        catalog.update_group("web_search", {"settings": {"max_results": 50}})
    with pytest.raises(ValueError):
        catalog.update_group("web_search", {"settings": {"unknown": 1}})
    catalog.update_group("web_search", {"settings": {"max_results": 3}})
    assert catalog.group_config("web_search")["settings"]["max_results"] == 3


def test_model_description_override_and_restore():
    default = catalog.manifest("web_search")["model_description"]
    catalog.update_group("web_search", {"model_description": "Search the web for current facts and cite every source used."})
    config = catalog.group_config("web_search")
    assert config["model_description_customised"] and config["model_description"].startswith("Search the web for current")
    catalog.update_group("web_search", {"model_description": default})
    assert not catalog.group_config("web_search")["model_description_customised"]
    with pytest.raises(ValueError):
        catalog.update_group("web_search", {"model_description": "too short"})


def test_scene_hints_route_weather_and_rates_but_not_ordinary_chat():
    assert catalog.scene_match("web_search", "查一下今天的天气")
    assert catalog.scene_match("web_search", "What's the NZD to USD exchange rate?")
    assert not catalog.scene_match("web_search", "帮我解释一下这个 Python 函数")
    # English hints match whole words only: "today" is not found inside "todays_report.csv".
    assert not catalog.scene_hint_matches("open todays_report.csv", ["today"])


def test_planned_groups_cannot_be_assigned():
    # V2.20.0.0: PDF is implemented. V2.22.8.0: OCR too (needs_setup where Apple Vision is missing).
    # V2.22.12.0: image processing too (needs_setup without Pillow); no group is planned any more.
    assert _capability("image_processing")["status"] in {"available", "needs_setup"}
    assert "image_processing" in get_assignable_capability_ids()
    assert not [item for item in catalog.manifests() if item.get("planned")]
    assert _capability("ocr")["status"] in {"available", "needs_setup"} and "ocr" in get_assignable_capability_ids()
    assert _capability("pdf_processing")["status"] == "available" and "pdf_processing" in get_assignable_capability_ids()


def test_merged_capability_ids_keep_working():
    assert normalize_capabilities(["data_cleaning", "data_export", "data_analysis"]) == ["workspace_file_management", "data_analysis"]
    assert "workspace_modify" in resolve_agent_tool_permissions(["data_export"])["effective_tools"]
    assert {"data_cleaning", "data_export"} <= get_assignable_capability_ids()


def test_agent_with_merged_ids_gets_the_new_id_and_a_descriptive_note(tmp_path):
    from backend.agents.agent_registry import AgentRegistry
    registry = AgentRegistry(role_directory=Path(__file__).parent.parent / "prompts" / "roles", config_path=tmp_path / "agents.json")
    created = registry.create_custom({"display_name": "Cleaner", "role_prompt": "Clean data", "model": "m",
                                      "capabilities": ["data_cleaning", "data_analysis"]})
    assert created["capabilities"] == ["workspace_file_management", "data_analysis"]
    assert "Data Cleaning" in created["capability_notes"]


# --- web_search --------------------------------------------------------------

def _serpapi_transport(captured):
    def handler(request):
        captured.append(request)
        return httpx.Response(200, json={
            "answer_box": {"type": "weather_result", "temperature": "21", "unit": "Celsius", "weather": "Showers", "location": "Auckland"},
            "organic_results": [{"title": "MetService", "snippet": "Showers clearing", "link": "https://metservice.com", "position": 1}],
        })
    return httpx.MockTransport(handler)


def test_web_search_uses_query_key_and_returns_compact_results(monkeypatch):
    credentials.save("serpapi", value="serp-key-0123456789")
    captured = []
    real_client = httpx.AsyncClient
    monkeypatch.setattr(web_search.httpx, "AsyncClient", lambda **kwargs: real_client(transport=_serpapi_transport(captured)))
    result = asyncio.run(web_search.run_web_search("奥克兰今天天气"))
    assert captured[0].url.params["api_key"] == "serp-key-0123456789"
    assert captured[0].url.params["hl"] == "zh-cn"
    assert result["answer_box"]["temperature"] == "21"
    assert result["results"] == [{"title": "MetService", "snippet": "Showers clearing", "link": "https://metservice.com"}]
    assert "MetService" in web_search.format_results(result)


def test_web_search_refuses_when_not_ready_and_hides_key_in_errors(monkeypatch):
    with pytest.raises(RuntimeError):
        asyncio.run(web_search.run_web_search("weather"))
    credentials.save("serpapi", value="serp-key-0123456789")

    def failing(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")
    real_client = httpx.AsyncClient
    monkeypatch.setattr(web_search.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(failing)))
    with pytest.raises(RuntimeError) as error:
        asyncio.run(web_search.run_web_search("weather"))
    assert "serp-key-0123456789" not in str(error.value) and "***" in str(error.value)


def test_web_search_description_mentions_location():
    language.update_settings(location="Auckland, New Zealand")
    assert "Auckland, New Zealand" in web_search.model_description()


# --- API tools ---------------------------------------------------------------

def _registry(tmp_path):
    return ToolRegistry(tmp_path / "tools.json")


BASE = {"name": "Weather", "description": "Current weather for a city; use when the user asks about weather.",
        "category": "api", "endpoint": "https://api.example.com/weather", "method": "GET",
        "parameters": {"q": {"type": "string"}}, "required": ["q"]}


def _no_dns(monkeypatch):
    monkeypatch.setattr(ToolRegistry, "_validate_endpoint", staticmethod(lambda value, local_service=False: value))


def test_api_tool_query_auth_fixed_params_and_result_fields(tmp_path, monkeypatch):
    _no_dns(monkeypatch)
    credentials.save("openweather", value="ow-key-abcdef123", name="OpenWeather")
    registry = _registry(tmp_path)
    tool = registry.create({**BASE, "auth_type": "query", "auth_name": "appid", "credential_id": "openweather",
                            "fixed_params": {"units": "metric"}, "result_fields": ["main.temp", "weather.0.description"]})
    captured = []

    def handler(request):
        captured.append(request)
        return httpx.Response(200, json={"main": {"temp": 19.5, "humidity": 70}, "weather": [{"description": "light rain"}]})
    real_client = httpx.AsyncClient
    monkeypatch.setattr("backend.tools.tool_registry.httpx.AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    result = asyncio.run(registry.execute(tool, {"q": "Auckland"}, test=True))
    params = captured[0].url.params
    assert params["appid"] == "ow-key-abcdef123" and params["units"] == "metric" and params["q"] == "Auckland"
    assert "Authorization" not in captured[0].headers
    assert result["data"] == {"main.temp": 19.5, "weather.0.description": "light rain"}


def test_api_tool_header_auth_and_redacted_errors(tmp_path, monkeypatch):
    _no_dns(monkeypatch)
    credentials.save("serper", value="serper-key-998877", name="Serper")
    registry = _registry(tmp_path)
    tool = registry.create({**BASE, "auth_type": "header", "auth_name": "X-API-KEY", "credential_id": "serper"})
    registry.set_enabled(tool["tool_id"], True)
    tool = registry.get(tool["tool_id"])

    def handler(request):
        assert request.headers["X-API-KEY"] == "serper-key-998877"
        return httpx.Response(500, json={"error": "boom"})
    real_client = httpx.AsyncClient
    monkeypatch.setattr("backend.tools.tool_registry.httpx.AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    with pytest.raises(RuntimeError) as error:
        asyncio.run(registry.execute(tool, {"q": "x"}))
    assert "serper-key-998877" not in str(error.value)


def test_api_tool_validation_rules(tmp_path, monkeypatch):
    _no_dns(monkeypatch)
    registry = _registry(tmp_path)
    with pytest.raises(ValueError):
        registry.create({**BASE, "description": "too short"})
    with pytest.raises(ValueError):
        registry.create({**BASE, "auth_type": "query"})
    with pytest.raises(ValueError):
        registry.create({**BASE, "auth_type": "bearer"})
    with pytest.raises(ValueError):
        registry.create({**BASE, "fixed_params": {"q": "fixed"}})


def test_local_service_only_on_loopback():
    assert ToolRegistry._validate_endpoint("http://localhost:8080/search", True) == "http://localhost:8080/search"
    assert ToolRegistry._validate_endpoint("http://127.0.0.1:9000/ocr", True)
    for bad in ("http://192.168.1.20:8080/search", "http://example.com/search", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            ToolRegistry._validate_endpoint(bad, True)
    with pytest.raises(ValueError):
        ToolRegistry._validate_endpoint("http://localhost:8080/search")


def test_api_tool_status_reports_missing_credential_and_short_legacy_description():
    language.update_settings(language="en")
    legacy = {"enabled": True, "description": "阿大使", "credential_env": ""}
    assert ToolRegistry.status(legacy) == ("needs_setup", [
        "The description is too short for the model to know when to call it (at least 20 characters)."])
    keyed = {"enabled": True, "description": "x" * 30, "auth_type": "bearer", "credential_id": "missing_key"}
    assert ToolRegistry.status(keyed)[0] == "needs_setup"
    assert ToolRegistry.status({"enabled": False})[0] == "disabled"


# --- endpoints ---------------------------------------------------------------

def test_tool_catalog_and_credential_endpoints(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main
    monkeypatch.setattr(main, "TOOL_REGISTRY_FILE", tmp_path / "tools.json")
    language.update_settings(language="en")
    client = TestClient(main.app)
    data = client.get("/api/tool-catalog").json()
    assert {group["group_id"] for group in data["builtin"]} >= {"file_read", "web_search", "pdf"}
    assert any(item["id"] == "web_search" for item in data["setup_needed"])
    assert data["optional_tool_limit"] == 8
    saved = client.put("/api/credentials/serpapi", json={"value": "key-from-page-0000"}).json()
    assert saved["credential"]["masked"] == "…0000" and "key-from-page-0000" not in str(saved)
    data = client.get("/api/tool-catalog").json()
    assert not any(item["id"] == "web_search" for item in data["setup_needed"])
    assert client.patch("/api/tool-groups/web_search", json={"settings": {"max_results": 4}}).status_code == 200
    assert client.patch("/api/tool-groups/file_read", json={"enabled": False}).status_code == 400
    assert client.delete("/api/credentials/serpapi").json()["credential"]["configured"] is False
