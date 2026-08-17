import unittest
from unittest.mock import patch

import ai_runtime


class OpenCodeProviderTests(unittest.TestCase):
    def test_catalog_keeps_all_live_free_models_and_excludes_paid_models(self):
        catalog = {
            "data": [
                {"id": "big-pickle", "object": "model", "owned_by": "opencode"},
                {"id": "deepseek-v4-flash-free", "object": "model", "owned_by": "opencode"},
                {"id": "north-mini-code-free", "object": "model", "owned_by": "opencode"},
                {"id": "deepseek-v4-flash", "object": "model", "owned_by": "opencode"},
                {"id": "provider/free-with-pricing", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "provider/paid", "pricing": {"prompt": "0.1", "completion": "0.2"}},
            ]
        }
        with patch.object(ai_runtime, "_json_request", return_value=catalog) as request:
            result = ai_runtime.list_opencode_models()

        self.assertTrue(result["ok"])
        self.assertEqual(
            [model["id"] for model in result["models"]],
            ["big-pickle", "deepseek-v4-flash-free", "north-mini-code-free", "provider/free-with-pricing"],
        )
        self.assertEqual(request.call_args.args[0], "https://opencode.ai/zen/v1/models")
        self.assertIsNone(request.call_args.kwargs["headers"])

    def test_catalog_can_send_optional_bearer_key(self):
        with patch.object(ai_runtime, "_json_request", return_value={"data": []}) as request:
            ai_runtime.list_opencode_models(api_key="  test-key  ")

        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})

    def test_console_gateway_uses_existing_openai_chat_contract(self):
        response = {"choices": [{"message": {"content": "READY"}, "finish_reason": "stop"}]}
        with patch.object(ai_runtime, "_json_request", return_value=response) as request:
            result = ai_runtime.openai_chat_result(
                "https://opencode.ai/zen/v1",
                "deepseek-v4-flash-free",
                [{"role": "user", "content": "Reply with exactly READY"}],
            )

        self.assertEqual(result["content"], "READY")
        self.assertEqual(request.call_args.args[0], "https://opencode.ai/zen/v1/chat/completions")
        self.assertEqual(request.call_args.args[1]["model"], "deepseek-v4-flash-free")
        self.assertEqual(request.call_args.kwargs["headers"], {})

    def test_optional_console_key_is_sent_as_bearer_auth(self):
        response = {"choices": [{"message": {"content": "READY"}, "finish_reason": "stop"}]}
        with patch.object(ai_runtime, "_json_request", return_value=response) as request:
            ai_runtime.openai_chat_result(
                "https://opencode.ai/zen/v1",
                "hy3-free",
                [{"role": "user", "content": "READY"}],
                api_key="  test-key  ",
            )

        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})


if __name__ == "__main__":
    unittest.main()
