"""Streaming, grounded answers and long-transcript chunking for llm_client.

No network: urlopen is replaced with a recorder that returns server-sent-event
streams (or plain JSON, for servers that ignore `stream`).
"""
import json
import threading
import unittest
import urllib.error
from unittest import mock

import helpers  # noqa: F401  (puts the project root on sys.path)

import llm_client


class FakeHeaders:
    def __init__(self, content_type):
        self._content_type = content_type

    def get_content_type(self):
        return self._content_type


class FakeStream:
    def __init__(self, lines, content_type="text/event-stream"):
        self._lines = [line.encode("utf-8") for line in lines]
        self.headers = FakeHeaders(content_type)
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def read(self):
        return b"".join(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False


class Recorder:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class StreamTestCase(unittest.TestCase):
    def run_with(self, responses, call):
        recorder = Recorder(responses)
        with mock.patch.object(llm_client.urllib.request, "urlopen", recorder), mock.patch.object(
            llm_client.time, "sleep", lambda _seconds: None
        ):
            result = call()
        return result, recorder

    @staticmethod
    def request_body(request):
        return json.loads(request.data.decode("utf-8"))

    def custom(self, **overrides):
        config = {
            "llm_provider": "custom",
            "llm_custom_base_url": "https://api.example.com/v1",
            "llm_model": "acme-1",
            "custom_api_key": "byo",
            "llm_effort": "balanced",
        }
        config.update(overrides)
        return config

    def collect(self, responses, call):
        pieces = []
        value = None

        def wrapped():
            nonlocal value
            value = call(pieces.append)
            return value

        result, recorder = self.run_with(responses, wrapped)
        return result, recorder, pieces


class ChatStreamTests(StreamTestCase):
    def test_openai_compatible_stream_assembles_deltas(self):
        stream = FakeStream(
            [
                'data: {"choices":[{"delta":{"content":"**Key Points**\\n"}}]}',
                'data: {"choices":[{"delta":{"content":"- one"}}]}',
                "data: [DONE]",
            ]
        )
        text, recorder, pieces = self.collect(
            [stream], lambda on_delta: llm_client.breakdown_summary(self.custom(), "source", on_delta=on_delta)
        )
        self.assertEqual(text, "**Key Points**\n- one")
        self.assertEqual(pieces, ["**Key Points**\n", "- one"])
        body = self.request_body(recorder.requests[0])
        self.assertTrue(body["stream"])
        self.assertTrue(recorder.requests[0].full_url.endswith("/chat/completions"))

    def test_gemini_stream_uses_alt_sse_and_key(self):
        stream = FakeStream(
            [
                'data: {"candidates":[{"content":{"parts":[{"text":"- a"}]}}]}',
                'data: {"candidates":[{"content":{"parts":[{"text":"- b"}]}}]}',
            ]
        )
        text, recorder, _pieces = self.collect(
            [stream],
            lambda on_delta: llm_client.breakdown_summary(
                {"llm_provider": "gemini", "gemini_api_key": "g-key"}, "s", on_delta=on_delta
            ),
        )
        self.assertEqual(text, "- a- b")
        url = recorder.requests[0].full_url
        self.assertIn(":streamGenerateContent?alt=sse&key=g-key", url)

    def test_anthropic_stream_reads_content_block_deltas(self):
        stream = FakeStream(
            [
                'data: {"type":"message_start"}',
                'data: {"type":"content_block_delta","delta":{"text":"- claude"}}',
                'data: {"type":"message_stop"}',
            ]
        )
        text, recorder, _pieces = self.collect(
            [stream],
            lambda on_delta: llm_client.breakdown_summary(
                {"llm_provider": "anthropic", "anthropic_api_key": "ak"}, "s", on_delta=on_delta
            ),
        )
        self.assertEqual(text, "- claude")
        self.assertEqual(self.request_body(recorder.requests[0])["stream"], True)

    def test_openai_responses_stream_then_chat_fallback_on_404(self):
        error = urllib.error.HTTPError(
            "https://example.test", 404, "missing", {}, None
        )
        error.read = lambda: b'{"error":{"message":"no such route"}}'
        stream = FakeStream(['data: {"choices":[{"delta":{"content":"- fallback"}}]}', "data: [DONE]"])
        text, recorder, _pieces = self.collect(
            [error, stream],
            lambda on_delta: llm_client.breakdown_summary(
                {"llm_provider": "openai", "openai_api_key": "sk"}, "s", on_delta=on_delta
            ),
        )
        self.assertEqual(text, "- fallback")
        self.assertTrue(recorder.requests[0].full_url.endswith("/responses"))
        self.assertTrue(recorder.requests[1].full_url.endswith("/chat/completions"))


class StreamEdgeCaseTests(StreamTestCase):
    def test_server_that_ignores_stream_returns_one_json_document(self):
        stream = FakeStream(
            ['{"choices":[{"message":{"content":"- whole answer"}}]}'],
            content_type="application/json",
        )
        text, _recorder, pieces = self.collect(
            [stream],
            lambda on_delta: llm_client.breakdown_summary(self.custom(), "s", on_delta=on_delta),
        )
        self.assertEqual(text, "- whole answer")
        self.assertEqual(pieces, ["- whole answer"])

    def test_cancel_before_any_event_raises_cancelled(self):
        cancel = threading.Event()
        cancel.set()
        stream = FakeStream(['data: {"choices":[{"delta":{"content":"x"}}]}'])
        with self.assertRaises(llm_client.Cancelled):
            self.run_with(
                [stream],
                lambda: llm_client.breakdown_summary(self.custom(), "s", on_delta=lambda _p: None, cancel=cancel),
            )

    def test_an_error_event_becomes_an_llm_error(self):
        stream = FakeStream(
            ['data: {"error":{"message":"quota exceeded"}}'], content_type="text/event-stream"
        )
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [stream],
                lambda: llm_client.breakdown_summary(self.custom(), "s", on_delta=lambda _p: None),
            )
        self.assertIn("quota exceeded", str(ctx.exception))

    def test_empty_stream_is_reported_as_an_empty_answer(self):
        stream = FakeStream(["data: [DONE]"])
        with self.assertRaises(llm_client.LLMError) as ctx:
            self.run_with(
                [stream],
                lambda: llm_client.breakdown_summary(self.custom(), "s", on_delta=lambda _p: None),
            )
        self.assertIn("empty answer", str(ctx.exception))


PASSAGES = [
    {
        "recording_id": "r1",
        "text": "The rent goes up by four percent next March.",
        "heading": "Lease call",
        "kind": "transcript",
        "recorded_at": "2026-02-01T10:00:00Z",
        "snippet": "rent goes up",
    },
    {
        "recording_id": "r1",
        "text": "Dana sends the signed copy to legal.",
        "heading": "Lease call",
        "kind": "transcript",
        "recorded_at": "2026-02-01T10:00:00Z",
        "snippet": "Dana sends",
    },
    {
        "recording_id": "r1",
        "text": "A third passage from the same recording.",
        "heading": "Lease call",
        "kind": "transcript",
        "recorded_at": "2026-02-01T10:00:00Z",
        "snippet": "third",
    },
]


class AskTests(StreamTestCase):
    def test_ask_grounds_the_prompt_in_numbered_excerpts(self):
        stream = FakeStream(
            ['data: {"choices":[{"delta":{"content":"In March [1]."}}]}', "data: [DONE]"]
        )
        result, recorder, pieces = self.collect(
            [stream],
            lambda on_delta: llm_client.ask_library(
                self.custom(), "When does the rent go up?", PASSAGES, on_delta=on_delta
            ),
        )
        answer, chosen = result
        self.assertEqual(answer, "In March [1].")
        self.assertEqual(len(chosen), 2, "the per-recording cap keeps one recording from filling the window")
        body = self.request_body(recorder.requests[0])
        self.assertIn("When does the rent go up?", body["messages"][1]["content"])
        self.assertIn("[1] Lease call", body["messages"][1]["content"])
        self.assertIn("Answer from the excerpts only", body["messages"][0]["content"])
        self.assertLessEqual(body["max_tokens"], 1200)

    def test_ask_without_a_match_explains_itself_before_calling_a_provider(self):
        with self.assertRaises(llm_client.LLMError) as ctx:
            llm_client.ask_library(self.custom(), "anything", [])
        self.assertIn("Nothing in your library matched", str(ctx.exception))

    def test_ask_for_a_local_server_repeats_the_rules_in_the_prompt(self):
        stream = FakeStream(['data: {"choices":[{"delta":{"content":"ok [1]"}}]}', "data: [DONE]"])
        config = {
            "llm_provider": "local",
            "llm_base_url": "http://127.0.0.1:11434/v1",
            "llm_model": "llama3",
        }
        result, recorder, _pieces = self.collect(
            [stream],
            lambda on_delta: llm_client.ask_library(config, "rent?", PASSAGES, on_delta=on_delta),
        )
        self.assertEqual(result[0], "ok [1]")
        body = self.request_body(recorder.requests[0])
        self.assertIn("Answer from the excerpts only", body["messages"][1]["content"])


class ChunkTests(StreamTestCase):
    def test_chunk_summary_uses_the_part_prompt_and_keeps_bullets(self):
        response = FakeStream(
            [json.dumps({"choices": [{"message": {"content": "- rent +4%"}}]})],
            content_type="application/json",
        )
        text, recorder = self.run_with(
            [response],
            lambda: llm_client.summarize_chunk(self.custom(), "long transcript part", index=2, total=5),
        )
        self.assertEqual(text, "- rent +4%")
        body = self.request_body(recorder.requests[0])
        self.assertIn("part 2 of 5", body["messages"][1]["content"])
        self.assertIn("long transcript part", body["messages"][1]["content"])
        self.assertEqual(body["max_tokens"], 700)


if __name__ == "__main__":
    unittest.main()
