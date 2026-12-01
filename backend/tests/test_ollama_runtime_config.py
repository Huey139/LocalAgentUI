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
