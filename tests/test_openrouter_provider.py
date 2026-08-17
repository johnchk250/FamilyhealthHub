import unittest
from unittest.mock import patch

import ai_runtime


class OpenRouterProviderTests(unittest.TestCase):
    def test_null_json_content_retries_without_response_format(self):
        responses = [
            {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]},
            {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]},
        ]
        payloads = []

        def request(url, payload=None, **kwargs):
            payloads.append(dict(payload or {}))
            return responses[len(payloads) - 1]

        with patch.object(ai_runtime, "_json_request", side_effect=request) as mocked_request:
            result = ai_runtime.openai_chat_result(
                "https://openrouter.ai/api/v1",
                "provider/free-reasoner",
                [{"role": "user", "content": "Return JSON"}],
                json_mode=True,
                json_schema={"type": "object"},
            )

        self.assertEqual(result["content"], '{"ok": true}')
        self.assertEqual(mocked_request.call_count, 2)
        self.assertIn("response_format", payloads[0])
        self.assertNotIn("response_format", payloads[1])

    def test_null_non_json_content_is_a_provider_error_not_literal_none(self):
        response = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
        with patch.object(ai_runtime, "_json_request", return_value=response):
            with self.assertRaisesRegex(ai_runtime.AIError, "no final text.*finish_reason=length"):
                ai_runtime.openai_chat_result(
                    "https://openrouter.ai/api/v1",
                    "provider/free-reasoner",
                    [{"role": "user", "content": "Reply"}],
                )

    def test_gemini_uses_plain_json_mode_without_nested_schema_extension(self):
        response = {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]}
        with patch.object(ai_runtime, "_json_request", return_value=response) as request:
            ai_runtime.openai_chat_result(
                "https://generativelanguage.googleapis.com/v1beta/openai/",
                "gemini-test",
                [{"role": "user", "content": "Return JSON"}],
                json_mode=True,
                json_schema={"type": "object"},
            )

        self.assertEqual(request.call_args.args[1]["response_format"], {"type": "json_object"})

    def test_catalog_keeps_free_text_models_and_exposes_efforts(self):
        catalog = {
            "data": [
                {
                    "id": "provider/free-reasoner",
                    "name": "Free Reasoner",
                    "pricing": {"prompt": "0", "completion": "0"},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "reasoning": {
                        "supported_efforts": ["low", "medium", "high"],
                        "default_effort": "medium",
                        "mandatory": False,
                    },
                },
                {
                    "id": "provider/paid",
                    "name": "Paid Model",
                    "pricing": {"prompt": "0.000001", "completion": "0"},
                },
                {
                    "id": "provider/free-embedding",
                    "name": "Free Embedding",
                    "pricing": {"prompt": "0", "completion": "0"},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["embedding"]},
                },
            ]
        }
        with patch.object(ai_runtime, "_json_request", return_value=catalog):
            result = ai_runtime.list_openrouter_models()

        self.assertTrue(result["ok"])
        self.assertEqual([model["id"] for model in result["models"]], ["provider/free-reasoner"])
        self.assertEqual(result["models"][0]["efforts"], [{"value": "low"}, {"value": "medium"}, {"value": "high"}])
        self.assertEqual(result["models"][0]["default_effort"], "medium")

    def test_reasoning_effort_uses_openrouter_request_shape(self):
        response = {"choices": [{"message": {"content": "READY"}, "finish_reason": "stop"}]}
        with patch.object(ai_runtime, "_json_request", return_value=response) as request:
            result = ai_runtime.openai_chat_result(
                "https://openrouter.ai/api/v1",
                "provider/free-reasoner",
                [{"role": "user", "content": "Reply with exactly READY"}],
                api_key=" test-key ",
                reasoning_effort="high",
            )

        self.assertEqual(result["content"], "READY")
        self.assertEqual(request.call_args.args[0], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(request.call_args.args[1]["reasoning"], {"effort": "high"})
        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})


if __name__ == "__main__":
    unittest.main()
