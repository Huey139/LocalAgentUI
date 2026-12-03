import asyncio
import json

import pytest

from backend import main


def test_runtime_config_defaults_are_per_model(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    first = main._get_model_runtime_config("qwen3:4b")
    second = main._get_model_runtime_config("llama3.2:3b")
    assert first["num_ctx"] == 32768
    assert first["application_budget_tokens"] + first["output_reserve_tokens"] == first["num_ctx"]
    assert second["model"] == "llama3.2:3b"
    assert second["num_ctx"] == first["num_ctx"]


def test_runtime_config_persists_models_independently(monkeypatch, tmp_path):
    path = tmp_path / "ollama_runtime.json"
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", path)
    config = main._read_ollama_runtime_config()
    config["models"]["qwen3:4b"] = {"model": "qwen3:4b", "num_ctx": 16384}
    main._write_ollama_runtime_config(config)
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["models"]["qwen3:4b"]["num_ctx"] == 16384
    assert "llama3.2:3b" not in loaded["models"]
    assert path.with_suffix(".tmp").exists() is False


def test_runtime_config_api_rejects_budget_over_target(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    payload = main.OllamaRuntimeConfigUpdate(
        model="qwen3:4b", num_ctx=8192, application_budget_tokens=8192,
        output_reserve_tokens=2048, warning_threshold_percent=80,
        recovery_threshold_percent=70, apply=False,
    )
    with pytest.raises(Exception):
        import asyncio
        asyncio.run(main.update_ollama_runtime_config(payload))


def test_warning_recovery_threshold_order():
    payload = main.OllamaRuntimeConfigUpdate(
        model="qwen3:4b", num_ctx=32768, application_budget_tokens=28672,
        output_reserve_tokens=4096, warning_threshold_percent=80,
        recovery_threshold_percent=70, apply=False,
    )
    assert payload.recovery_threshold_percent < payload.warning_threshold_percent


def test_valid_runtime_config_is_saved_without_requiring_ollama(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    payload = main.OllamaRuntimeConfigUpdate(
        model="qwen3:4b", num_ctx=32768, application_budget_tokens=28672,
        output_reserve_tokens=4096, warning_threshold_percent=80,
        recovery_threshold_percent=70, apply=False,
    )
    import asyncio
    result = asyncio.run(main.update_ollama_runtime_config(payload))
    assert result["saved"] is True
    assert result["runtime"]["status"] == "saved_pending_reload"
    saved = json.loads((tmp_path / "ollama_runtime.json").read_text(encoding="utf-8"))
    assert saved["models"]["qwen3:4b"]["num_ctx"] == 32768


def test_get_context_settings_follows_main_agent_model(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    monkeypatch.setattr(main, "MAIN_AGENT_CONFIG_FILE", tmp_path / "main_agent_config.json")
    main.MAIN_AGENT_CONFIG_FILE.write_text(json.dumps({"model": "model-b"}), encoding="utf-8")
    result = asyncio.run(main.get_context_settings())
    assert result["selected_model"] == "model-b"
    assert result["model"] == "model-b"
    assert result["num_ctx"] == 32768


def test_get_runtime_config_reports_context_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    config = main._read_ollama_runtime_config()
    config["models"]["qwen3:4b"] = {
        "model": "qwen3:4b", "num_ctx": 16384,
        "application_budget_tokens": 12288, "output_reserve_tokens": 4096,
        "warning_threshold_percent": 80, "recovery_threshold_percent": 70,
        "keep_alive": "10m",
    }
    main._write_ollama_runtime_config(config)

    async def fake_status(_model):
        return {"loaded": True, "actual_runtime_context": 4096, "status_source": "ollama_api_ps"}

    monkeypatch.setattr(main, "_ollama_runtime_status", fake_status)
    result = asyncio.run(main.get_ollama_runtime_config("qwen3:4b"))

    assert result["config"]["num_ctx"] == 16384
    assert result["runtime"]["target_runtime_context"] == 16384
    assert result["runtime"]["actual_runtime_context"] == 4096
    assert result["runtime"]["status"] == "context_mismatch"


def test_reload_uses_persisted_context_in_explicit_ollama_preload(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OLLAMA_RUNTIME_CONFIG_FILE", tmp_path / "ollama_runtime.json")
    config = main._read_ollama_runtime_config()
    config["models"]["qwen3:4b"] = {
        "model": "qwen3:4b", "num_ctx": 16384,
        "application_budget_tokens": 11776, "output_reserve_tokens": 4608,
        "warning_threshold_percent": 80, "recovery_threshold_percent": 70,
        "keep_alive": "10m",
    }
    main._write_ollama_runtime_config(config)

    statuses = [
        {"loaded": False, "actual_runtime_context": None},
        {"loaded": True, "actual_runtime_context": 16384},
    ]

    async def fake_status(_model):
        return statuses.pop(0)

    posted = []

    class FakeResponse:
        content = b'{"done": true}'
        def raise_for_status(self):
            return None
        def json(self):
            return {"done": True}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def post(self, url, json):
            posted.append((url, json))
            return FakeResponse()

    monkeypatch.setattr(main, "_ollama_runtime_status", fake_status)
    monkeypatch.setattr(main.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(main._reload_ollama_model("qwen3:4b"))

    assert result["status"] == "applied"
    assert result["actual_runtime_context"] == 16384
    preload = next(body for url, body in posted if url.endswith("/api/generate"))
    assert preload["prompt"] == ""
    assert preload["options"]["num_ctx"] == 16384
    assert preload["keep_alive"] == "10m"
