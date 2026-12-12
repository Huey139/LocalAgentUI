from __future__ import annotations

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.core.logging_config import configure_logging, log_payload, shutdown_logging
from backend.core.logging_context import log_context
from backend.core.request_middleware import RequestContextMiddleware


class LoggingConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.log_dir = Path(self.temp_dir.name) / "logs"

    def tearDown(self):
        shutdown_logging()
        logging.getLogger().handlers.clear()
        self.temp_dir.cleanup()

    def configure(self, **overrides):
        env = {
            "LOG_ENABLED": "true",
            "LOG_MODE": "NORMAL",
            "LOG_LEVEL": "",
            "LOG_ACCESS_ENABLED": "true",
            "LOG_RUNTIME_ENABLED": "true",
            "LOG_MAX_SIZE_MB": "10",
            "LOG_BACKUP_COUNT": "3",
            "LOCAL_AGENT_LOG_DIR": str(self.log_dir),
        }
        env.update({key: str(value) for key, value in overrides.items()})
        return configure_logging(env=env)

    def read_jsonl(self, filename):
        path = self.log_dir / filename
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    def test_normal_mode_routes_application_runtime_access_and_errors(self):
        self.configure()
        app = logging.getLogger("local_agent")
        runtime = logging.getLogger("local_agent.runtime")
        access = logging.getLogger("local_agent.access")
        with log_context(correlation_id="corr-test", chat_id="chat-test", agent_id="main_agent"):
            app.info("application event", extra={"event": "test_app"})
            runtime.info("[MODEL_RUNTIME] model=test phase=verified")
            access.info("HTTP request", extra={"event": "http_request", "http_method": "GET", "http_path": "/api/status", "status_code": 200, "duration_ms": 12.5})
            app.error("failure event", extra={"event": "test_error"})
        app_rows = self.read_jsonl("app.jsonl")
        error_rows = self.read_jsonl("error.jsonl")
        runtime_rows = self.read_jsonl("model_runtime.jsonl")
        access_rows = self.read_jsonl("access.jsonl")
        self.assertTrue(any(row["event"] == "test_app" for row in app_rows))
        self.assertTrue(any(row["event"] == "model_runtime" for row in app_rows))
        self.assertTrue(any(row["event"] == "test_error" for row in error_rows))
        self.assertTrue(any(row["event"] == "model_runtime" for row in runtime_rows))
        self.assertTrue(any(row["event"] == "http_request" for row in access_rows))
        app_row = next(row for row in app_rows if row["event"] == "test_app")
        self.assertEqual(app_row["correlation_id"], "corr-test")
        self.assertEqual(app_row["chat_id"], "chat-test")
        self.assertEqual(app_row["agent_id"], "main_agent")

    def test_error_only_suppresses_info_but_keeps_errors(self):
        self.configure(LOG_MODE="ERROR_ONLY")
        logger = logging.getLogger("local_agent")
        logger.info("should not be written")
        logger.error("must be written")
        app_rows = self.read_jsonl("app.jsonl")
        error_rows = self.read_jsonl("error.jsonl")
        self.assertFalse(any("should not be written" in row["message"] for row in app_rows))
        self.assertTrue(any("must be written" in row["message"] for row in error_rows))

    def test_disabled_mode_creates_no_log_files(self):
        self.configure(LOG_MODE="DISABLED")
        logging.getLogger("local_agent").info("suppressed")
        self.assertFalse(self.log_dir.exists())

    def test_runtime_channel_can_be_disabled_without_disabling_error_channel(self):
        self.configure(LOG_RUNTIME_ENABLED="false")
        logging.getLogger("local_agent.runtime").info("[MODEL_RUNTIME] model=test phase=prepare")
        logging.getLogger("local_agent.runtime").error("[MODEL_RUNTIME] model=test phase=failed")
        self.assertEqual(self.read_jsonl("model_runtime.jsonl"), [])
        self.assertFalse(any(row.get("event") == "model_runtime" for row in self.read_jsonl("app.jsonl")))
        self.assertTrue(any(row.get("event") == "model_runtime" for row in self.read_jsonl("error.jsonl")))

    def test_redaction_masks_credentials(self):
        self.configure()
        logging.getLogger("local_agent").warning("api_key=abc123 Bearer abc.def.ghi password=hunter2")
        rows = self.read_jsonl("app.jsonl")
        message = rows[-1]["message"]
        self.assertNotIn("abc123", message)
        self.assertNotIn("abc.def.ghi", message)
        self.assertNotIn("hunter2", message)
        self.assertIn("[REDACTED]", message)


    def test_payload_trace_is_opt_in_and_redacts_credentials(self):
        self.configure(LOG_PAYLOAD_ENABLED="true")
        with log_context(request_id="req-payload", chat_id="chat-payload"):
            log_payload("frontend_chat_request", {
                "content": "Analyse retail sales",
                "api_key": "secret-value-123",
                "nested": {"password": "hunter2"},
            }, direction="inbound", transport="http_json")
        rows = self.read_jsonl("payload.jsonl")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event"], "frontend_chat_request")
        self.assertEqual(rows[0]["direction"], "inbound")
        self.assertEqual(rows[0]["chat_id"], "chat-payload")
        payload_text = json.dumps(rows[0]["payload"], ensure_ascii=False)
        self.assertIn("Analyse retail sales", payload_text)
        self.assertNotIn("secret-value-123", payload_text)
        self.assertNotIn("hunter2", payload_text)

    def test_payload_trace_is_disabled_by_default(self):
        self.configure()
        log_payload("should_not_be_written", {"content": "private"})
        self.assertEqual(self.read_jsonl("payload.jsonl"), [])

    def test_rotation_creates_backup_files(self):
        self.configure(LOG_MAX_SIZE_MB="1", LOG_BACKUP_COUNT="2")
        logger = logging.getLogger("local_agent")
        for index in range(5000):
            logger.info("rotation test %s %s", index, "x" * 300)
        self.assertTrue((self.log_dir / "app.jsonl.1").exists())

    def test_level_override_is_respected(self):
        self.configure(LOG_MODE="NORMAL", LOG_LEVEL="WARNING")
        logger = logging.getLogger("local_agent")
        logger.info("filtered")
        logger.warning("visible")
        rows = self.read_jsonl("app.jsonl")
        self.assertFalse(any("filtered" in row["message"] for row in rows))
        self.assertTrue(any("visible" in row["message"] for row in rows))


class RequestContextMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def test_context_headers_and_access_event(self):
        with tempfile.TemporaryDirectory() as directory:
            configure_logging(env={
                "LOG_ENABLED": "true", "LOG_MODE": "NORMAL",
                "LOCAL_AGENT_LOG_DIR": str(Path(directory) / "logs"),
                "LOG_ACCESS_ENABLED": "true", "LOG_RUNTIME_ENABLED": "true",
            })
            sent = []
            async def app(scope, receive, send):
                from backend.core.logging_context import get_log_context
                self.assertEqual(get_log_context().get("chat_id"), "chat-123")
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"ok"})
            middleware = RequestContextMiddleware(app)
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}
            async def send(message):
                sent.append(message)
            scope = {
                "type": "http", "method": "GET", "path": "/api/chats/chat-123/messages",
                "query_string": b"", "headers": [(b"x-correlation-id", b"corr-http")],
            }
            await middleware(scope, receive, send)
            start = next(item for item in sent if item["type"] == "http.response.start")
            headers = dict(start["headers"])
            self.assertEqual(headers[b"x-correlation-id"], b"corr-http")
            access_path = Path(directory) / "logs" / "access.jsonl"
            row = json.loads(access_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["chat_id"], "chat-123")
            self.assertEqual(row["correlation_id"], "corr-http")
            shutdown_logging()


if __name__ == "__main__":
    unittest.main()
