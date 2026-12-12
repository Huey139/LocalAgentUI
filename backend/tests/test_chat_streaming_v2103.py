from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from backend import main


class _FakeStreamResponse:
    def __init__(self, lines):
        self.lines = lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _FakeClient:
    def __init__(self, lines):
        self.response = _FakeStreamResponse(lines)
        self.calls = []

    def stream(self, method, url, headers=None, json=None):
        self.calls.append((method, url, headers, json))
        return self.response


class ChatStreamingTests(unittest.TestCase):
    def test_final_stream_message_replaces_persisted_partial_instead_of_appending(self):
        chat = {"messages": [
            {"id": "user-1", "role": "user", "content": "hello", "sequence": 1},
            {"id": "assistant-partial-1", "role": "assistant", "content": "Hel",
             "sequence": 2, "streaming": True, "stream_request_id": "req-1",
             "created_at": "2026-12-03T10:00:00Z"},
        ]}
        finalized = main._upsert_streamed_assistant_message(
            chat,
            {"role": "assistant", "content": "Hello!", "created_at": "2026-12-03T10:00:02Z"},
            "req-1",
        )
        assistant_messages = [m for m in chat["messages"] if m.get("role") == "assistant"]
        self.assertEqual(len(assistant_messages), 1)
        self.assertEqual(finalized["id"], "assistant-partial-1")
        self.assertEqual(finalized["sequence"], 2)
        self.assertEqual(finalized["content"], "Hello!")
        self.assertFalse(finalized["streaming"])
        self.assertEqual(finalized["created_at"], "2026-12-03T10:00:00Z")

    def test_final_stream_message_appends_when_no_partial_checkpoint_exists(self):
        chat = {"messages": [{"role": "user", "content": "hello"}]}
        main._upsert_streamed_assistant_message(
            chat, {"role": "assistant", "content": "Hello!"}, "req-2"
        )
        self.assertEqual(
            [m["content"] for m in chat["messages"] if m.get("role") == "assistant"],
            ["Hello!"],
        )

    def test_final_stream_message_does_not_replace_another_request_checkpoint(self):
        chat = {"messages": [
            {"id": "assistant-other", "role": "assistant", "content": "Other",
             "streaming": True, "stream_request_id": "req-other"},
        ]}
        main._upsert_streamed_assistant_message(
            chat, {"role": "assistant", "content": "Current"}, "req-current"
        )
        self.assertEqual(len([m for m in chat["messages"] if m.get("role") == "assistant"]), 2)
        self.assertEqual(chat["messages"][0]["content"], "Other")
        self.assertEqual(chat["messages"][1]["content"], "Current")


    def test_native_streamed_text_and_tool_calls_are_normalized(self):
        lines = [
            json.dumps({"message": {"role": "assistant", "content": "Hello "}, "done": False}),
            json.dumps({"message": {"role": "assistant", "content": "world"}, "done": False}),
            json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "read_file", "arguments": {"path": "sales.csv"}}}
            ]}, "done": True, "prompt_eval_count": 12, "eval_count": 5}),
        ]
        client = _FakeClient(lines)
        deltas = []

        async def on_delta(event):
            deltas.append(event)

        async def matching_status(_model):
            target = int(main._get_model_runtime_config("qwen3:4b")["num_ctx"])
            return {"loaded": True, "actual_runtime_context": target, "status_source": "ollama_api_ps"}

        from unittest.mock import patch
        with patch.object(main, "_ollama_runtime_status", matching_status):
            result = asyncio.run(main._stream_ollama_chat_completion(client, {
                "model": "qwen3:4b", "messages": [{"role": "user", "content": "read file"}], "stream": True,
            }, on_delta))
        message = result["choices"][0]["message"]
        self.assertEqual(message["content"], "Hello world")
        self.assertEqual(message["tool_calls"][0]["function"]["name"], "read_file")
        self.assertEqual(json.loads(message["tool_calls"][0]["function"]["arguments"]), {"path": "sales.csv"})
        self.assertEqual("".join(item["content"] for item in deltas), "Hello world")
        self.assertEqual(client.calls[0][0], "POST")
        self.assertTrue(client.calls[0][1].endswith("/api/chat"))
        self.assertEqual(client.calls[0][3]["options"]["num_ctx"], main._get_model_runtime_config("qwen3:4b")["num_ctx"])


    def test_sse_endpoint_emits_delta_and_completion_events(self):
        async def fake_send_message(chat_id, payload, event_callback=None):
            await event_callback({"type": "delta", "content": "streamed "})
            await event_callback({"type": "delta", "content": "answer"})
            return {"chat": {"id": chat_id, "messages": []}, "answer": "streamed answer"}

        async def run():
            fake_chat = {"id": "chat-test", "messages": []}
            with patch.object(main, "send_message", side_effect=fake_send_message), \
                 patch.object(main, "_get_chat", return_value=([fake_chat], fake_chat)), \
                 patch.object(main, "_write_chats"):
                response = await main.stream_chat_message("chat-test", main.SendMessage(content="hello", request_id="req-test"))
                chunks = []
                async for chunk in response.body_iterator:
                    chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
                return "".join(chunks)

        output = asyncio.run(run())
        self.assertIn("event: status\ndata:", output)
        self.assertIn("event: delta\ndata:", output)
        self.assertIn("\n\n", output)
        self.assertNotIn(r"\\n", output)
        self.assertIn("streamed ", output)
        self.assertIn("event: done\ndata:", output)
        self.assertIn('"answer": "streamed answer"', output)

    def test_native_stream_usage_is_preserved(self):
        lines = [
            json.dumps({"message": {"role": "assistant", "content": "ok"}, "done": False}),
            json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 12, "eval_count": 2}),
        ]
        async def matching_status(_model):
            target = int(main._get_model_runtime_config("qwen3:4b")["num_ctx"])
            return {"loaded": True, "actual_runtime_context": target, "status_source": "ollama_api_ps"}
        from unittest.mock import patch
        with patch.object(main, "_ollama_runtime_status", matching_status):
            result = asyncio.run(main._stream_ollama_chat_completion(_FakeClient(lines), {
                "model": "qwen3:4b", "messages": [], "stream": True,
            }))
        self.assertEqual(result["usage"]["prompt_tokens"], 12)
        self.assertEqual(result["usage"]["completion_tokens"], 2)


    def test_send_message_forwards_stream_callback_to_message_implementation(self):
        captured = {}

        class _FakeConnection:
            def __enter__(self):
                return self
            def __exit__(self, exc_type, exc, tb):
                return False
            def execute(self, *args, **kwargs):
                class _Result:
                    def fetchone(self):
                        return None
                return _Result()

        async def fake_impl(chat_id, payload, event_callback=None):
            captured["callback"] = event_callback
            if event_callback:
                await event_callback({"type": "delta", "content": "hello"})
            return {"chat": {"id": chat_id, "messages": []}, "answer": "hello"}

        async def run():
            chat = {"id": "chat-callback", "messages": []}
            events = []
            async def callback(event):
                events.append(event)
            with patch.object(main, "connect", return_value=_FakeConnection()):
                with patch.object(main, "_get_chat", return_value=([chat], chat)):
                    with patch.object(main, "_write_chats"):
                        with patch.object(main, "_send_message_impl", side_effect=fake_impl):
                            result = await main.send_message(
                                "chat-callback",
                                main.SendMessage(content="hello", request_id="callback-test"),
                                event_callback=callback,
                            )
            return result, events

        result, events = asyncio.run(run())
        self.assertEqual(result["answer"], "hello")
        self.assertIsNotNone(captured.get("callback"))
        self.assertEqual(events, [{"type": "delta", "content": "hello"}])


    def test_native_stream_thinking_is_not_logged_or_emitted_and_finish_reason_is_kept(self):
        from backend.core import ollama_native
        logged = []
        original = ollama_native.log_payload
        ollama_native.log_payload = lambda event, data, **kwargs: logged.append((event, data))
        try:
            lines = [
                json.dumps({"message": {"role": "assistant", "content": "", "thinking": "secret reasoning"}, "done": False}),
                json.dumps({"message": {"role": "assistant", "content": "done", "thinking": "more secret"}, "done": True, "done_reason": "stop", "eval_count": 10}),
            ]
            client = _FakeClient(lines)
            result = asyncio.run(ollama_native.ollama_native_chat(
                client, "http://localhost:11434",
                {"model": "qwen3:4b", "messages": [{"role": "user", "content": "test"}], "stream": True, "think": True},
                num_ctx=20480,
            ))
        finally:
            ollama_native.log_payload = original
        self.assertEqual(result["choices"][0]["message"]["content"], "done")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")
        self.assertEqual(result["diagnostics"]["thinking_characters"], len("secret reasoning") + len("more secret"))
        self.assertNotIn("secret reasoning", json.dumps(logged))
        self.assertNotIn("more secret", json.dumps(logged))


if __name__ == "__main__":
    unittest.main()
