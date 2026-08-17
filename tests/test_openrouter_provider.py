import unittest
from unittest.mock import patch

import ai_runtime


class OpenRouterProviderTests(unittest.TestCase):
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
