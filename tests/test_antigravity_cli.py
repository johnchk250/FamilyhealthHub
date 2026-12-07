import base64
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_runtime


class _FakeAntigravityAcp:
    instances = []
    stream_events = None

    def __init__(self, workdir, timeout=420):
        self.workdir = Path(workdir)
        self.timeout = timeout
        self.sent = []
        self.events = iter(
            self.stream_events
            if self.stream_events is not None
            else [
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "acp_session_1",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "READY"},
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "result": {"stopReason": "end_turn", "usage": {"totalTokens": 42}},
                },
            ]
        )
        self.instances.append(self)

    def __enter__(self):
        self.sent.append({"method": "initialize", "id": 1})
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def request(self, request_id, method, params=None, timeout=None):
        self.sent.append({"id": request_id, "method": method, "params": params or {}})
        if method == "session/new":
            return {
                "sessionId": "acp_session_1",
                "models": {
                    "currentModelId": "gemini-4-hydrogen-high",
                    "availableModels": [
                        {"modelId": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen (High)"},
                        {"modelId": "gemini-4-hydrogen-low", "name": "Gemini 4 Hydrogen (Low)"},
                    ],
                },
                "configOptions": [
                    {
                        "id": "model",
                        "currentValue": "gemini-4-hydrogen",
                        "options": [{"value": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen"}],
                    },
                    {
                        "id": "thought_level",
                        "currentValue": "high",
                        "options": [
                            {"value": "low", "name": "Low"},
                            {"value": "medium", "name": "Medium"},
                            {"value": "high", "name": "High"},
                            {"value": "xhigh", "name": "Extra"},
                        ],
                    },
                ],
                "_meta": {
                    "antigravity": {
                        "tier": {"id": "g1-pro-tier", "name": "Google AI Pro · Trial"},
                    }
                },
            }
        return {}

    def _send(self, message):
        self.sent.append(message)

    def notify(self, method, params=None):
        self.sent.append({"method": method, "params": params or {}})

    def _read_message(self, timeout):
        return next(self.events)


class AntigravityCliTests(unittest.TestCase):
    def setUp(self):
        ai_runtime.close_antigravity_cli()
        _FakeAntigravityAcp.instances = []
        _FakeAntigravityAcp.stream_events = None

    def tearDown(self):
        ai_runtime.close_antigravity_cli()

    def test_sentinel_and_default_model_override(self):
        self.assertTrue(ai_runtime.is_antigravity_cli("ANTIGRAVITY://CLI/"))
        self.assertFalse(ai_runtime.is_antigravity_cli("https://generativelanguage.googleapis.com/v1beta/openai/"))
        self.assertIsNone(ai_runtime._antigravity_model_override("antigravity-default"))
        self.assertIsNone(ai_runtime._antigravity_model_override("default"))
        self.assertEqual(ai_runtime._antigravity_model_override("gemini-4-hydrogen-low"), "gemini-4-hydrogen-low")

    def test_command_override_is_preferred(self):
        with patch.dict(os.environ, {"FHH_ANTIGRAVITY_COMMAND": r"C:\Tools\agy.exe"}, clear=False):
            argv = ai_runtime._antigravity_command_argv()
        self.assertEqual(argv[:2], [r"C:\Tools\agy.exe", "acp"])
        self.assertIn("--sandbox", argv)
        self.assertIn("--include-default-customizations=false", argv)

    def test_prompt_blocks_preserve_text_and_inline_images(self):
        raw = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        blocks = ai_runtime._antigravity_prompt_blocks(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Transcribe this."},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(raw).decode()}},
                    ],
                }
            ],
            json_instruction=True,
        )
        self.assertEqual(blocks[1]["type"], "image")
        self.assertEqual(blocks[1]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(blocks[1]["data"]), raw)
        self.assertIn("Return valid JSON only", blocks[0]["text"])
        self.assertIn("Transcribe this.", blocks[0]["text"])

    def test_antigravity_result_applies_model_effort_and_closes_session(self):
        with patch.object(ai_runtime, "_AntigravityAcpClient", _FakeAntigravityAcp):
            result = ai_runtime.antigravity_cli_result(
                "gemini-4-hydrogen-low",
                [{"role": "user", "content": "Reply with exactly READY"}],
                reasoning_effort="none",
                max_tokens=40,
            )
        self.assertEqual(result["content"], "READY")
        self.assertEqual(result["auth_mode"], "antigravity_cli")
        self.assertEqual(result["plan_type"], "Google AI Pro · Trial")
        self.assertEqual(result["model"], "gemini-4-hydrogen-low")
        sent = _FakeAntigravityAcp.instances[0].sent
        set_model = next(m for m in sent if m.get("method") == "session/set_model")
        self.assertEqual(set_model["params"]["modelId"], "gemini-4-hydrogen-low")
        set_thought = next(m for m in sent if m.get("method") == "session/set_config_option")
        self.assertEqual(set_thought["params"]["configId"], "thought_level")
        self.assertEqual(set_thought["params"]["value"], "low")
        self.assertTrue(any(m.get("method") == "session/close" for m in sent))

    def test_antigravity_rejects_tool_or_permission_requests(self):
        _FakeAntigravityAcp.stream_events = [
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "session/request_permission",
                "params": {"sessionId": "acp_session_1", "toolCall": {"name": "run_command"}},
            }
        ]
        with patch.object(ai_runtime, "_AntigravityAcpClient", _FakeAntigravityAcp):
            with self.assertRaisesRegex(ai_runtime.AIError, "text/image output only"):
                ai_runtime.antigravity_cli_result(
                    "antigravity-default",
                    [{"role": "user", "content": "Run a command"}],
                )
        sent = _FakeAntigravityAcp.instances[0].sent
        self.assertTrue(any(m.get("id") == 99 and m.get("result") == {"outcome": {"outcome": "cancelled"}} for m in sent))
        self.assertTrue(any(m.get("method") == "session/close" for m in sent))

    def test_openai_dispatch_and_model_catalog(self):
        expected = {"content": "OK", "finish_reason": "stop", "usage": {}, "plan_type": "Pro", "auth_mode": "antigravity_cli", "model": "gemini-4-hydrogen-high"}
        with patch.object(ai_runtime, "antigravity_cli_result", return_value=expected) as call:
            result = ai_runtime.openai_chat_result(
                "antigravity://cli",
                "antigravity-default",
                [{"role": "user", "content": "Hello"}],
                grammar="root ::= object",
            )
        self.assertEqual(result, expected)
        self.assertTrue(call.call_args.kwargs["json_mode"])

        with patch.object(ai_runtime, "_AntigravityAcpClient", _FakeAntigravityAcp):
            catalog = ai_runtime.list_antigravity_models()
        self.assertTrue(catalog["ok"])
        self.assertEqual([m["id"] for m in catalog["models"]], ["gemini-4-hydrogen-high", "gemini-4-hydrogen-low"])
        self.assertEqual(catalog["tier"], "Google AI Pro · Trial")


if __name__ == "__main__":
    unittest.main()
