from __future__ import annotations

import ipaddress
import json
import os
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ..core.language import pick
from . import credentials as tool_credentials

AUTH_TYPES = ("none", "bearer", "header", "query")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_RESULT_CHARS = 20000


class ToolRegistry:
    """Persistent registry for owner-configured HTTP API tools.

    Secrets are never stored here. A tool may reference an environment variable
    name; the value is resolved only inside the backend executor.
    """

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or Path.home() / "AgentWorkspace" / ".agent_state" / "tools.json"
        self.config_path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self) -> list[dict[str, Any]]:
        try:
            value = json.loads(self.config_path.read_text(encoding="utf-8"))
            return value if isinstance(value, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write(self, items: list[dict[str, Any]]) -> None:
        temp = self.config_path.with_suffix(".tmp")
        temp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        temp.replace(self.config_path)

    @staticmethod
    def _validate_endpoint(endpoint: str, local_service: bool = False) -> str:
        parsed = urlparse(endpoint.strip())
        if local_service:
            # Opt-in for a service on this computer (for example a local search or
            # OCR server). Only loopback addresses; never another LAN host.
            if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in LOCAL_HOSTS \
                    or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("A local service must be http(s)://localhost, 127.0.0.1 or [::1], without credentials, query strings or fragments.")
            return endpoint.strip()
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("API endpoint must be an HTTPS URL without embedded credentials, query strings or fragments. Pass request values as tool parameters.")
        host = parsed.hostname.lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Local and internal hostnames are not allowed for configurable API tools.")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)]
            except OSError as exc:
                raise ValueError("API hostname could not be resolved.") from exc
        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("API endpoint must resolve only to public IP addresses.")
        return endpoint.strip()

    @staticmethod
    def _validate(item: dict[str, Any]) -> dict[str, Any]:
        name = str(item.get("name", "")).strip()
        description = str(item.get("description", "")).strip()
        category = str(item.get("category", "other")).strip().lower()
        local_service = bool(item.get("local_service"))
        endpoint = ToolRegistry._validate_endpoint(str(item.get("endpoint", "")), local_service)
        method = str(item.get("method", "GET")).upper()
        if not name or len(name) > 80 or not description or len(description) > 500:
            raise ValueError("Tool name and description are required (maximum 80 and 500 characters).")
        if len(description) < 20:
            raise ValueError("The description is what the model reads to decide when to call the tool: write at least 20 characters about what it returns and when to use it.")
        if method not in {"GET", "POST"}:
            raise ValueError("Only GET and POST methods are supported.")
        if category not in {"search", "database", "file", "code", "api", "other"}:
            raise ValueError("Unsupported tool category.")
        function_name = str(item.get("function_name") or "").strip()
        if not function_name:
            function_name = "api_" + uuid.uuid4().hex[:12]
        if not function_name.replace("_", "").isalnum() or len(function_name) > 64:
            raise ValueError("Invalid tool function name.")
        properties = item.get("parameters", {})
        if not isinstance(properties, dict) or len(properties) > 30:
            raise ValueError("Parameters must be a JSON object with at most 30 fields.")
        required = item.get("required", [])
        if not isinstance(required, list) or any(key not in properties for key in required):
            raise ValueError("Required parameters must reference defined parameter names.")
        for key, definition in properties.items():
            if not isinstance(key, str) or not key.replace("_", "").isalnum() or not isinstance(definition, dict):
                raise ValueError("Each parameter needs a simple name and a definition.")
            if definition.get("type", "string") not in {"string", "number", "integer", "boolean"}:
                raise ValueError("Only string, number, integer and boolean parameters are supported.")
        auth_env = str(item.get("credential_env") or "").strip()
        if auth_env and (not auth_env.replace("_", "").isalnum() or auth_env.upper() != auth_env):
            raise ValueError("Credential reference must be an uppercase environment variable name.")
        credential_id = str(item.get("credential_id") or "").strip()
        auth_type = str(item.get("auth_type") or ("bearer" if (auth_env or credential_id) else "none")).strip().lower()
        if auth_type not in AUTH_TYPES:
            raise ValueError(f"Authentication must be one of: {', '.join(AUTH_TYPES)}.")
        auth_name = str(item.get("auth_name") or "").strip()
        if auth_type in {"header", "query"}:
            if not auth_name or len(auth_name) > 60 or not all(ch.isalnum() or ch in "-_" for ch in auth_name):
                raise ValueError("Enter the header or query parameter name that carries the key (letters, digits, - and _).")
        else:
            auth_name = ""
        if auth_type != "none" and not (credential_id or auth_env):
            raise ValueError("This authentication method needs a credential: pick one from Keys & connections.")
        if auth_type == "none":
            credential_id, auth_env = "", ""
        fixed = item.get("fixed_params") or {}
        if not isinstance(fixed, dict) or len(fixed) > 20:
            raise ValueError("Fixed parameters must be an object with at most 20 entries.")
        for key, value in fixed.items():
            if not isinstance(key, str) or not key.replace("_", "").replace("-", "").isalnum() or not isinstance(value, (str, int, float, bool)):
                raise ValueError("Each fixed parameter needs a simple name and a text, number or true/false value.")
            if key in properties:
                raise ValueError(f"'{key}' is both a fixed parameter and a model parameter; keep one.")
            if auth_type == "query" and key == auth_name:
                raise ValueError("The key's query parameter is filled from the credential; do not add it as a fixed parameter.")
        result_fields = item.get("result_fields") or []
        if not isinstance(result_fields, list) or len(result_fields) > 20 or any(not isinstance(path, str) or not path.strip() or len(path) > 120 for path in result_fields):
            raise ValueError("Result fields must be a list of at most 20 dotted paths, such as main.temp or results.0.title.")
        scene_hints = item.get("scene_hints") or []
        if not isinstance(scene_hints, list) or len(scene_hints) > 30:
            raise ValueError("Scene hints must be a list of at most 30 words.")
        return {
            "name": name, "description": description, "category": category,
            "endpoint": endpoint, "method": method, "function_name": function_name,
            "parameters": properties, "required": required, "credential_env": auth_env,
            "credential_id": credential_id, "auth_type": auth_type, "auth_name": auth_name,
            "fixed_params": fixed, "result_fields": [path.strip() for path in result_fields],
            "scene_hints": [str(hint).strip()[:40] for hint in scene_hints if str(hint).strip()],
            "local_service": local_service,
        }

    def list_tools(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._read()]

    def get(self, tool_id: str) -> dict[str, Any] | None:
        return next((dict(item) for item in self._read() if item.get("tool_id") == tool_id), None)

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        item = self._validate(payload)
        items = self._read()
        if any(existing["function_name"] == item["function_name"] for existing in items):
            raise ValueError("A tool with this function name already exists.")
        now = datetime.now(timezone.utc).isoformat()
        item.update(tool_id=f"tool_{uuid.uuid4().hex[:12]}", enabled=False, created_at=now, updated_at=now, version=1, implementation_type="api")
        items.append(item)
        self._write(items)
        return dict(item)

    def update(self, tool_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        items = self._read()
        index = next((i for i, item in enumerate(items) if item.get("tool_id") == tool_id), None)
        if index is None:
            raise KeyError("Tool not found.")
        update_payload = dict(payload)
        existing = items[index]
        update_payload.setdefault("function_name", existing.get("function_name"))
        item = self._validate(update_payload)
        if any(other.get("function_name") == item["function_name"] and other.get("tool_id") != tool_id for other in items):
            raise ValueError("A tool with this function name already exists.")
        old = items[index]
        item.update(tool_id=tool_id, enabled=bool(old.get("enabled", False)), created_at=old["created_at"], updated_at=datetime.now(timezone.utc).isoformat(), version=int(old.get("version", 1)) + 1, implementation_type="api")
        items[index] = item
        self._write(items)
        return dict(item)

    def set_enabled(self, tool_id: str, enabled: bool) -> dict[str, Any]:
        items = self._read()
        item = next((entry for entry in items if entry.get("tool_id") == tool_id), None)
        if item is None:
            raise KeyError("Tool not found.")
        item["enabled"] = bool(enabled)
        item["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._write(items)
        return dict(item)

    def delete(self, tool_id: str) -> None:
        items = self._read()
        remaining = [item for item in items if item.get("tool_id") != tool_id]
        if len(remaining) == len(items):
            raise KeyError("Tool not found.")
        self._write(remaining)

    @staticmethod
    def _secret(item: dict[str, Any]) -> str:
        if item.get("credential_id"):
            return tool_credentials.resolve(item["credential_id"])[0]
        if item.get("credential_env"):
            return os.getenv(item["credential_env"], "").strip()
        return ""

    @staticmethod
    def _auth_type(item: dict[str, Any]) -> str:
        return item.get("auth_type") or ("bearer" if (item.get("credential_env") or item.get("credential_id")) else "none")

    @classmethod
    def status(cls, item: dict[str, Any]) -> tuple[str, list[str]]:
        """ready / needs_setup / disabled, computed like a built-in group's."""
        if not item.get("enabled"):
            return "disabled", [pick("已停用。", "Disabled.")]
        problems = []
        if cls._auth_type(item) != "none" and not cls._secret(item):
            name = item.get("credential_id") or item.get("credential_env")
            problems.append(pick(f"缺少凭据：{name}。在「密钥与连接」里填写。", f"Missing credential: {name}. Add it under Keys & connections."))
        if len(str(item.get("description") or "")) < 20:
            problems.append(pick("说明太短，模型不知道什么时候该调用它（至少 20 个字符）。", "The description is too short for the model to know when to call it (at least 20 characters)."))
        return ("needs_setup" if problems else "ready"), problems

    @staticmethod
    def _pick_fields(data: Any, paths: list[str]) -> dict[str, Any]:
        picked: dict[str, Any] = {}
        for path in paths:
            value: Any = data
            for part in path.split("."):
                if isinstance(value, dict):
                    value = value.get(part)
                elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                    value = value[int(part)]
                else:
                    value = None
                if value is None:
                    break
            picked[path] = value
        return picked

    async def execute(self, item: dict[str, Any], arguments: dict[str, Any], *, test: bool = False) -> dict[str, Any]:
        """Call the API. ``test`` runs a disabled tool once from the Tool page."""
        if not item.get("enabled") and not test:
            raise PermissionError("This tool is disabled.")
        unknown = set(arguments) - set(item.get("parameters", {}))
        missing = set(item.get("required", [])) - set(arguments)
        if unknown or missing:
            raise ValueError(f"Invalid arguments. Unknown: {sorted(unknown)}; missing: {sorted(missing)}")
        endpoint = self._validate_endpoint(item["endpoint"], bool(item.get("local_service")))
        headers: dict[str, str] = {"Accept": "application/json"}
        params: dict[str, Any] = {**arguments, **(item.get("fixed_params") or {})}
        auth_type = self._auth_type(item)
        secret = ""
        if auth_type != "none":
            secret = self._secret(item)
            if not secret:
                raise RuntimeError(f"Credential '{item.get('credential_id') or item.get('credential_env')}' is not configured. Add it under Keys & connections.")
            if auth_type == "bearer":
                headers["Authorization"] = f"Bearer {secret}"
            elif auth_type == "header":
                headers[item["auth_name"]] = secret
        query_auth = {item["auth_name"]: secret} if auth_type == "query" else {}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0), follow_redirects=False, trust_env=False) as client:
                if item["method"] == "GET":
                    response = await client.get(endpoint, params={**params, **query_auth}, headers=headers)
                else:
                    response = await client.post(endpoint, params=query_auth or None, json=params, headers=headers)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            # httpx messages carry the URL, and a query-string key with it.
            raise RuntimeError(tool_credentials.redact(f"API request failed: {exc}", [secret])) from None
        if len(response.content) > 1_000_000:
            raise ValueError("API response exceeded the 1 MB limit.")
        try:
            data = response.json()
        except ValueError:
            data = {"text": response.text[:MAX_RESULT_CHARS]}
        if item.get("result_fields"):
            data = self._pick_fields(data, item["result_fields"])
        text = json.dumps(data, ensure_ascii=False, default=str)
        if secret and secret in text:
            data = json.loads(tool_credentials.redact(text, [secret]))
            text = json.dumps(data, ensure_ascii=False, default=str)
        if len(text) > MAX_RESULT_CHARS:
            return {"status_code": response.status_code, "truncated": True,
                    "data_preview": text[:MAX_RESULT_CHARS],
                    "note": "The response was cut to 20,000 characters. Set Result fields on the Tool page to keep only what is needed."}
        return {"status_code": response.status_code, "data": data}
