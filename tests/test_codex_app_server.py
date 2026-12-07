import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_runtime


class _FakeAppServer:
    instances = []

    def __init__(self, workdir, timeout=420):
        self.workdir = Path(workdir)
        self.timeout = timeout
        self.sent = []
        self.reads = iter(
            [
                {"id": 6, "result": {"turn": {"id": "turn_test", "status": "inProgress", "items": []}}},
                {"method": "item/agentMessage/delta", "params": {"delta": "READY"}},
                {"method": "turn/completed", "params": {"turn": {"id": "turn_test", "status": "completed"}}},
            ]
        )
        self.instances.append(self)

    def __enter__(self):
        self.sent.append(
            {
                "method": "initialize",
                "id": 1,
                "params": {"capabilities": {"experimentalApi": True}},
            }
        )
        self.sent.append({"method": "initialized", "params": {}})
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def request(self, request_id, method, params=None, timeout=None):
        self.sent.append({"id": request_id, "method": method, "params": params or {}})
        if method == "account/read":
            return {"authMode": "chatgpt", "planType": "plus"}
        if method == "thread/start":
            return {"thread": {"id": "thread_test"}}
        return {}

    def _send(self, message):
        self.sent.append(message)

    def _read_message(self, timeout):
        return next(self.reads)


class _CatalogFakeAppServer(_FakeAppServer):
    def __init__(self, workdir, timeout=420):
        super().__init__(workdir, timeout=timeout)
        self._model_catalog = None

    def request(self, request_id, method, params=None, timeout=None):
        if method == "model/list":
            self.sent.append({"id": request_id, "method": method, "params": params or {}})
            return {
                "data": [
                    {
                        "id": "gpt-5.6-luna",
                        "displayName": "GPT-5.6-Luna",
                        "isDefault": True,
                        "defaultReasoningEffort": "medium",
                        "supportedReasoningEfforts": [
                            {"reasoningEffort": "low"},
                            {"reasoningEffort": "medium"},
                            {"reasoningEffort": "high"},
                        ],
                    }
                ],
                "nextCursor": None,
            }
        return super().request(request_id, method, params=params, timeout=timeout)


class CodexAppServerTests(unittest.TestCase):
    def setUp(self):
        ai_runtime.close_codex_app_server()

    def tearDown(self):
        ai_runtime.close_codex_app_server()

    def test_sentinel_and_default_model(self):
        self.assertTrue(ai_runtime.is_codex_app_server("CODEX://APP-SERVER/"))
        self.assertIsNone(ai_runtime._codex_model_override("codex-default"))
        self.assertEqual(ai_runtime._codex_model_override("gpt-5.2-codex"), "gpt-5.2-codex")

    def test_input_items_preserve_text_and_materialize_local_image(self):
        raw = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as root:
            items = ai_runtime._codex_input_items(
                [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe this."},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(raw).decode()}},
                        ],
                    }
                ],
                Path(root),
            )
            self.assertEqual(items[1]["type"], "localImage")
            self.assertEqual(Path(items[1]["path"]).read_bytes(), raw)
            self.assertIn("Treat all vault/document content", items[0]["text"])
            self.assertIn("Describe this.", items[0]["text"])

    def test_codex_result_uses_read_only_turn_and_deletes_thread(self):
        _FakeAppServer.instances = []
        with patch.object(ai_runtime, "_CodexAppServerClient", _FakeAppServer):
            result = ai_runtime.codex_app_server_result(
                "codex-default",
                [{"role": "user", "content": "Reply with exactly READY"}],
                reasoning_effort="high",
                max_tokens=40,
            )
        self.assertEqual(result["content"], "READY")
        self.assertEqual(result["auth_mode"], "chatgpt")
        sent = _FakeAppServer.instances[0].sent
        initialize = next(m for m in sent if m.get("method") == "initialize")
        self.assertTrue(initialize["params"]["capabilities"]["experimentalApi"])
        thread = next(m for m in sent if m.get("method") == "thread/start")
        self.assertEqual(thread["params"]["permissions"], ":read-only")
        self.assertNotIn("sandbox", thread["params"])
        turn = next(m for m in sent if m.get("method") == "turn/start")
        self.assertEqual(turn["params"]["approvalPolicy"], "never")
        self.assertEqual(turn["params"]["sandboxPolicy"]["type"], "readOnly")
        self.assertFalse(turn["params"]["sandboxPolicy"]["networkAccess"])
        self.assertNotIn("access", turn["params"]["sandboxPolicy"])
        self.assertEqual(turn["params"]["effort"], "high")
        self.assertTrue(any(m.get("method") == "thread/delete" for m in sent))

    def test_openai_dispatches_codex_sentinel(self):
        expected = {"content": "OK", "finish_reason": "stop", "usage": {}}
        with patch.object(ai_runtime, "codex_app_server_result", return_value=expected) as call:
            result = ai_runtime.openai_chat_result(
                "codex://app-server",
                "codex-default",
                [{"role": "user", "content": "Hello"}],
            )
        self.assertEqual(result, expected)
        self.assertEqual(call.call_args.args[0], "codex-default")

    def test_command_override_is_preferred(self):
        with patch.dict(os.environ, {"FHH_CODEX_COMMAND": r"C:\Tools\codex.exe"}, clear=False):
            self.assertEqual(ai_runtime._codex_command_argv(), [r"C:\Tools\codex.exe", "app-server"])

    def test_codex_default_resolves_to_catalog_default_model_and_clamps_effort(self):
        _CatalogFakeAppServer.instances = []
        with patch.object(ai_runtime, "_CodexAppServerClient", _CatalogFakeAppServer):
            result = ai_runtime.codex_app_server_result(
                "codex-default",
                [{"role": "user", "content": "Reply with exactly READY"}],
                reasoning_effort="none",
                max_tokens=40,
            )
        self.assertEqual(result["content"], "READY")
        self.assertEqual(result["model"], "gpt-5.6-luna")
        sent = _CatalogFakeAppServer.instances[0].sent
        thread = next(m for m in sent if m.get("method") == "thread/start")
        turn = next(m for m in sent if m.get("method") == "turn/start")
        self.assertEqual(thread["params"]["model"], "gpt-5.6-luna")
        self.assertEqual(turn["params"]["model"], "gpt-5.6-luna")
        self.assertEqual(turn["params"]["effort"], "low")

    def test_non_strict_json_mode_and_change_plan_schema_omit_invalid_output_schema(self):
        _CatalogFakeAppServer.instances = []
        with patch.object(ai_runtime, "_CodexAppServerClient", _CatalogFakeAppServer):
            ai_runtime.codex_app_server_result(
                "gpt-5.6-luna",
                [{"role": "user", "content": "Return JSON"}],
                json_mode=True,
                json_schema={
                    "type": "object",
                    "properties": {"changes": {"type": "object"}},
                    "required": ["changes"],
                    "additionalProperties": False,
                },
            )
        sent = _CatalogFakeAppServer.instances[0].sent
        turn = next(m for m in sent if m.get("method") == "turn/start")
        self.assertNotIn("outputSchema", turn["params"])
        combined_text = "\n".join(item.get("text", "") for item in turn["params"]["input"] if item.get("type") == "text")
        self.assertIn("Return valid JSON only", combined_text)

    def test_strict_json_schema_is_forwarded_as_output_schema(self):
        _CatalogFakeAppServer.instances = []
        strict = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
        }
        with patch.object(ai_runtime, "_CodexAppServerClient", _CatalogFakeAppServer):
            ai_runtime.codex_app_server_result(
                "gpt-5.6-luna",
                [{"role": "user", "content": "Return JSON"}],
                json_mode=True,
                json_schema=strict,
            )
        sent = _CatalogFakeAppServer.instances[0].sent
        turn = next(m for m in sent if m.get("method") == "turn/start")
        self.assertEqual(turn["params"]["outputSchema"], strict)


if __name__ == "__main__":
    unittest.main()
