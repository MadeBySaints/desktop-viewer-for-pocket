"""Tests for llm_client: request shapes per provider, retries, errors, models.

No network: urllib.request.urlopen is replaced with a recorder that replays
canned JSON payloads (or raises canned HTTPErrors).
"""
import json
import unittest
import urllib.error
from unittest import mock

import helpers  # noqa: F401  (puts the project root on sys.path)

import llm_client

GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": "**Key Points**\n- renew the lease"}]}}]}


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeHTTPError(urllib.error.HTTPError):
    """HTTPError whose body is available to .read(), like a real response."""

    def __init__(self, status, message="boom", payload=None):
        super().__init__("https://example.test", status, message, {}, None)
        self._payload = payload if payload is not None else {"error": {"message": message}}

    def read(self):
        if isinstance(self._payload, str):
            return self._payload.encode("utf-8")
        return json.dumps(self._payload).encode("utf-8")


def http_error(status, message="boom", payload=None):
    return FakeHTTPError(status, message, payload)


class Recorder:
    """Replays responses in order and records every Request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("unexpected extra request")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResponse(item)


class LLMTestCase(unittest.TestCase):
    def run_with(self, responses, call):
        recorder = Recorder(responses)
        with mock.patch.object(llm_client.urllib.request, "urlopen", recorder), mock.patch.object(
            llm_client.time, "sleep", lambda _seconds: None
        ):
            result = call()
        return result, recorder

    @staticmethod
    def body(request):
        return json.loads(request.data.decode("utf-8"))

    @staticmethod
    def headers(request):
        return {key.lower(): value for key, value in request.headers.items()}


class ResolveTests(LLMTestCase):
    def test_gemini_defaults_when_llm_fields_are_missing(self):
        spec = llm_client.resolve({"gemini_api_key": "g-key"})
        self.assertEqual(spec["provider"], "gemini")
        self.assertEqual(spec["kind"], "gemini")
        self.assertEqual(spec["model"], "gemini-flash-latest")
        self.assertEqual(spec["effort"], "balanced")

    def test_legacy_gemini_model_field_still_used(self):
        spec = llm_client.resolve({"gemini_api_key": "k", "gemini_model": "gemini-2.5-pro"})
        self.assertEqual(spec["model"], "gemini-2.5-pro")

    def test_explicit_model_and_effort_win(self):
        spec = llm_client.resolve(
            {
                "llm_provider": "openai",
                "llm_model": "gpt-6-luna",
                "llm_effort": "thorough",
                "openai_api_key": "k",
            }
        )
        self.assertEqual(spec["model"], "gpt-6-luna")
        self.assertEqual(spec["effort"], "thorough")

    def test_unknown_effort_falls_back(self):
        spec = llm_client.resolve({"gemini_api_key": "k", "llm_effort": "extreme"})
        self.assertEqual(spec["effort"], "balanced")

    def test_hosted_provider_without_key_explains_itself(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.resolve({"llm_provider": "anthropic"})
        self.assertIn("Anthropic", str(ctx.exception))
        self.assertIn("API key", str(ctx.exception))

    def test_unknown_provider(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.resolve({"llm_provider": "hal9000", "hal9000_api_key": "k"})
        self.assertIn("Unknown AI provider", str(ctx.exception))

    def test_local_needs_no_key_and_normalises_base_url(self):
        spec = llm_client.resolve(
            {"llm_provider": "local", "llm_model": "llama3.1:8b", "llm_base_url": "http://127.0.0.1:11434/"}
        )
        self.assertEqual(spec["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(spec["api_key"], "")

        spec = llm_client.resolve(
            {"llm_provider": "local", "llm_model": "m", "llm_base_url": "http://host:1234/v1/"}
        )
        self.assertEqual(spec["base_url"], "http://host:1234/v1")

        spec = llm_client.resolve({"llm_provider": "local", "llm_model": "m"})
        self.assertEqual(spec["base_url"], llm_client.DEFAULT_LOCAL_BASE)

    def test_local_without_model_is_an_error(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.resolve({"llm_provider": "local"})
        self.assertIn("model", str(ctx.exception).lower())

    def test_local_key_is_optional(self):
        spec = llm_client.resolve(
            {"llm_provider": "local", "llm_model": "m", "local_api_key": "secret"}
        )
        self.assertEqual(spec["api_key"], "secret")


class BringYourOwnProviderTests(LLMTestCase):
    """The "Other provider (bring your own)" option: any OpenAI-compatible API."""

    config = {
        "llm_provider": "custom",
        "custom_api_key": "byo-key",
        "llm_custom_base_url": "https://openrouter.ai/api/v1",
        "llm_model": "acme/sonnet-5.5",
    }

    def test_resolves_base_url_model_and_key(self):
        spec = llm_client.resolve(self.config)
        self.assertEqual(spec["provider"], "custom")
        self.assertEqual(spec["kind"], "openai")
        self.assertEqual(spec["base_url"], "https://openrouter.ai/api/v1")
        self.assertEqual(spec["api_key"], "byo-key")
        self.assertEqual(spec["model"], "acme/sonnet-5.5")
        self.assertIn("bring your own", spec["label"])

    def test_base_url_without_a_version_gets_v1(self):
        spec = llm_client.resolve(
            dict(self.config, llm_custom_base_url="https://api.example.com/openai/")
        )
        self.assertEqual(spec["base_url"], "https://api.example.com/openai/v1")
        # An address that already names its version is left alone.
        spec = llm_client.resolve(
            dict(self.config, llm_custom_base_url="https://api.example.com/v4")
        )
        self.assertEqual(spec["base_url"], "https://api.example.com/v4")
        # Pasting the endpoint itself is a common slip; accept it.
        spec = llm_client.resolve(
            dict(self.config, llm_custom_base_url="https://api.example.com/v2/chat/completions")
        )
        self.assertEqual(spec["base_url"], "https://api.example.com/v2")

    def test_missing_base_url_explains_itself(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.resolve(dict(self.config, llm_custom_base_url=""))
        self.assertIn("base URL", str(ctx.exception))

    def test_missing_model_explains_itself(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.resolve(dict(self.config, llm_model=""))
        self.assertIn("model", str(ctx.exception).lower())

    def test_key_is_optional(self):
        spec = llm_client.resolve(dict(self.config, custom_api_key=""))
        self.assertEqual(spec["api_key"], "")

    def test_request_goes_to_the_given_base_url(self):
        payload = {"choices": [{"message": {"content": "- byo point"}}]}
        text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(self.config, "source")
        )
        self.assertEqual(text, "- byo point")
        request = recorder.requests[0]
        self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(self.headers(request)["authorization"], "Bearer byo-key")
        body = self.body(request)
        self.assertEqual(body["model"], "acme/sonnet-5.5")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("Key Points", body["messages"][0]["content"])

    def test_lists_models_from_the_given_base_url(self):
        payload = {"data": [{"id": "acme-1"}, {"id": "acme-2"}]}
        models, recorder = self.run_with(
            [payload], lambda: llm_client.list_models(self.config)
        )
        self.assertEqual(models, ["acme-1", "acme-2"])
        self.assertEqual(recorder.requests[0].full_url, "https://openrouter.ai/api/v1/models")

    def test_local_and_custom_addresses_are_separate_fields(self):
        local = llm_client.resolve(
            {
                "llm_provider": "local",
                "llm_model": "llama3.1:8b",
                "llm_base_url": "http://127.0.0.1:11434",
            }
        )
        self.assertEqual(local["base_url"], "http://127.0.0.1:11434/v1")
        custom = llm_client.resolve(self.config)
        self.assertEqual(custom["base_url"], "https://openrouter.ai/api/v1")


class GeminiRequestTests(LLMTestCase):
    def config(self, effort="balanced"):
        return {"llm_provider": "gemini", "gemini_api_key": "g-key", "llm_effort": effort}

    def test_request_shape_and_text(self):
        text, recorder = self.run_with(
            [GEMINI_OK], lambda: llm_client.breakdown_summary(self.config(), "the summary")
        )
        self.assertEqual(text, "**Key Points**\n- renew the lease")
        request = recorder.requests[0]
        self.assertIn("gemini-flash-latest:generateContent", request.full_url)
        self.assertIn("key=g-key", request.full_url)
        body = self.body(request)
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], llm_client.SYSTEM_RULES)
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 1500)
        self.assertIn("the summary", body["contents"][0]["parts"][0]["text"])
        self.assertIn("200-300 words", body["contents"][0]["parts"][0]["text"])

    def test_effort_changes_token_budget_and_instruction(self):
        _text, recorder = self.run_with(
            [GEMINI_OK], lambda: llm_client.breakdown_summary(self.config("quick"), "s")
        )
        body = self.body(recorder.requests[0])
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 800)
        self.assertIn("under 120 words", body["contents"][0]["parts"][0]["text"])

    def test_blocked_prompt_is_reported(self):
        payload = {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with([payload], lambda: llm_client.breakdown_summary(self.config(), "s"))
        self.assertIn("SAFETY", str(ctx.exception))

    def test_empty_answer_is_reported(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with([{"candidates": []}], lambda: llm_client.breakdown_summary(self.config(), "s"))
        self.assertIn("empty answer", str(ctx.exception))


class OpenAITests(LLMTestCase):
    config = {"llm_provider": "openai", "openai_api_key": "sk-test", "llm_effort": "balanced"}

    def test_uses_responses_api(self):
        payload = {
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "- done"}]}
            ]
        }
        text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(self.config, "s")
        )
        self.assertEqual(text, "- done")
        request = recorder.requests[0]
        self.assertTrue(request.full_url.endswith("/v1/responses"))
        self.assertEqual(self.headers(request)["authorization"], "Bearer sk-test")
        body = self.body(request)
        self.assertEqual(body["instructions"], llm_client.SYSTEM_RULES)
        self.assertEqual(body["max_output_tokens"], 1500)
        self.assertIn("s", body["input"])

    def test_falls_back_to_chat_completions_on_404(self):
        payload = {"choices": [{"message": {"content": "- fallback"}}]}
        text, recorder = self.run_with(
                            [http_error(404, "no responses endpoint", {"error": {"message": "no responses endpoint"}}), payload],
            lambda: llm_client.breakdown_summary(self.config, "s"),
        )
        self.assertEqual(text, "- fallback")
        self.assertEqual(len(recorder.requests), 2)
        fallback = recorder.requests[1]
        self.assertTrue(fallback.full_url.endswith("/v1/chat/completions"))
        body = self.body(fallback)
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("max_completion_tokens", body)
        self.assertNotIn("temperature", body)


class AnthropicTests(LLMTestCase):
    def test_request_shape(self):
        payload = {"content": [{"type": "text", "text": "- a point"}]}
        config = {"llm_provider": "anthropic", "anthropic_api_key": "ak", "llm_effort": "thorough"}
        text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(config, "s")
        )
        self.assertEqual(text, "- a point")
        request = recorder.requests[0]
        self.assertTrue(request.full_url.endswith("/v1/messages"))
        headers = self.headers(request)
        self.assertEqual(headers["x-api-key"], "ak")
        self.assertEqual(headers["anthropic-version"], llm_client.ANTHROPIC_VERSION)
        body = self.body(request)
        self.assertEqual(body["model"], "claude-sonnet-5-5")
        self.assertEqual(body["max_tokens"], 3000)
        self.assertEqual(body["system"], llm_client.SYSTEM_RULES)
        self.assertNotIn("temperature", body)


class DeepSeekAndLocalTests(LLMTestCase):
    def test_deepseek_uses_chat_completions(self):
        payload = {"choices": [{"message": {"content": "- deepseek"}}]}
        config = {"llm_provider": "deepseek", "deepseek_api_key": "dk"}
        text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(config, "s")
        )
        self.assertEqual(text, "- deepseek")
        request = recorder.requests[0]
        self.assertTrue(request.full_url.endswith("api.deepseek.com/v1/chat/completions"))
        body = self.body(request)
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertIn("temperature", body)
        self.assertIn("max_tokens", body)

    def test_local_sends_rules_in_the_prompt_and_skips_auth(self):
        payload = {"choices": [{"message": {"content": "- local"}}]}
        config = {"llm_provider": "local", "llm_model": "llama3.1:8b"}
        text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(config, "s")
        )
        self.assertEqual(text, "- local")
        request = recorder.requests[0]
        self.assertTrue(request.full_url.endswith("/v1/chat/completions"))
        self.assertNotIn("authorization", self.headers(request))
        body = self.body(request)
        self.assertEqual(body["messages"][0]["content"], llm_client.SYSTEM_RULES)
        self.assertIn("Key Points", body["messages"][1]["content"])
        self.assertIn("not optional", body["messages"][1]["content"])

    def test_local_sends_auth_when_a_key_is_set(self):
        payload = {"choices": [{"message": {"content": "- local"}}]}
        config = {"llm_provider": "local", "llm_model": "m", "local_api_key": "tok"}
        _text, recorder = self.run_with(
            [payload], lambda: llm_client.breakdown_summary(config, "s")
        )
        self.assertEqual(self.headers(recorder.requests[0])["authorization"], "Bearer tok")


class FailureTests(LLMTestCase):
    config = {"llm_provider": "gemini", "gemini_api_key": "g-key"}

    def test_retries_a_503_then_succeeds(self):
        text, recorder = self.run_with(
            [http_error(503, "model overloaded"), GEMINI_OK],
            lambda: llm_client.breakdown_summary(self.config, "s"),
        )
        self.assertIn("renew the lease", text)
        self.assertEqual(len(recorder.requests), 2)

    def test_exhausted_503_names_the_cause_and_the_fix(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [http_error(503, "high demand")] * 3,
                lambda: llm_client.breakdown_summary(self.config, "s"),
            )
        error = ctx.exception
        self.assertEqual(error.status, 503)
        self.assertIn("overloaded", str(error))
        self.assertIn("different model", str(error))

    def test_401_says_the_key_was_rejected(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [http_error(401, "invalid key")],
                lambda: llm_client.breakdown_summary(self.config, "s"),
            )
        self.assertIn("rejected", str(ctx.exception))
        self.assertIn("invalid key", str(ctx.exception))

    def test_unreachable_server(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [urllib.error.URLError("connection refused")],
                lambda: llm_client.breakdown_summary(self.config, "s"),
            )
        self.assertIn("could not reach", str(ctx.exception))

    def test_error_payload_extraction(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [http_error(400, payload={"error": {"message": "bad model"}})],
                lambda: llm_client.breakdown_summary(self.config, "s"),
            )
        self.assertIn("bad model", str(ctx.exception))


class ModelListTests(LLMTestCase):
    def test_gemini_filters_to_generation_models(self):
        payload = {
            "models": [
                {"name": "models/gemini-4-neon", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        }
        models, recorder = self.run_with(
            [payload],
            lambda: llm_client.list_models({"llm_provider": "gemini", "gemini_api_key": "k"}),
        )
        self.assertEqual(models, ["gemini-4-neon"])
        self.assertIn("/models?", recorder.requests[0].full_url)

    def test_anthropic_model_list(self):
        payload = {"data": [{"id": "claude-sonnet-5-5"}, {"id": "claude-haiku-5-5"}]}
        models, recorder = self.run_with(
            [payload],
            lambda: llm_client.list_models(
                {"llm_provider": "anthropic", "anthropic_api_key": "k"}
            ),
        )
        self.assertEqual(models, ["claude-sonnet-5-5", "claude-haiku-5-5"])
        self.assertEqual(self.headers(recorder.requests[0])["x-api-key"], "k")

    def test_local_model_list_uses_the_configured_server(self):
        payload = {"data": [{"id": "llama3.1:8b"}]}
        models, recorder = self.run_with(
            [payload],
            lambda: llm_client.list_models(
                {"llm_provider": "local", "llm_model": "x", "llm_base_url": "http://127.0.0.1:1234"}
            ),
        )
        self.assertEqual(models, ["llama3.1:8b"])
        self.assertEqual(recorder.requests[0].full_url, "http://127.0.0.1:1234/v1/models")

    def test_check_reports_the_count(self):
        payload = {"data": [{"id": "gpt-6-sol"}, {"id": "gpt-6-luna"}]}
        (message, models), _recorder = self.run_with(
            [payload],
            lambda: llm_client.check({"llm_provider": "openai", "openai_api_key": "k"}),
        )
        self.assertIn("2 model", message)
        self.assertEqual(sorted(models), ["gpt-6-luna", "gpt-6-sol"])


if __name__ == "__main__":
    unittest.main()
