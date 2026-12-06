import os
import unittest
from unittest import mock

import helpers

helpers.isolate()

import breakdowns  # noqa: E402
import llm_client  # noqa: E402


CONFIG = {
    "llm_provider": "custom",
    "llm_custom_base_url": "https://api.example.com/v1",
    "llm_model": "acme-1",
    "custom_api_key": "k",
    "llm_effort": "balanced",
}

ANSWER = "**Key Points**\n- rent rises"


def long_text(sentences=900):
    return " ".join(
        f"Point {n} covers the warehouse lease and the March rent increase." for n in range(sentences)
    )


class PlanTests(unittest.TestCase):
    def test_short_source_is_one_request(self):
        self.assertEqual(breakdowns.plan("A short transcript."), ["A short transcript."])

    def test_empty_source_has_no_plan(self):
        self.assertEqual(breakdowns.plan("   "), [])

    def test_long_source_is_split_into_parts_without_losing_the_tail(self):
        text = long_text()
        chunks = breakdowns.plan(text)
        self.assertGreater(len(chunks), 1)
        self.assertIn("Point 899", chunks[-1])
        self.assertIn("Point 0", chunks[0])

    def test_absurdly_long_source_grows_the_parts_instead_of_dropping_them(self):
        text = " ".join(f"Sentence {n} about the lease." for n in range(20000))
        chunks = breakdowns.plan(text)
        # Parts grow up to the size cap rather than the tail being dropped, so
        # a recording longer than the cap is still fully covered.
        self.assertTrue(all(len(chunk) <= breakdowns.MAX_CHUNK_CHARS for chunk in chunks))
        self.assertIn("Sentence 0", chunks[0])
        self.assertIn("Sentence 19999", chunks[-1])


class CacheKeyTests(unittest.TestCase):
    def test_key_changes_with_model_effort_and_source(self):
        spec = llm_client.resolve(CONFIG)
        base = breakdowns.cache_key(spec, "source")
        self.assertEqual(base, breakdowns.cache_key(spec, "source"))
        self.assertNotEqual(base, breakdowns.cache_key(spec, "other source"))
        other = dict(spec, model="acme-2")
        self.assertNotEqual(base, breakdowns.cache_key(other, "source"))
        quick = dict(spec, effort="quick")
        self.assertNotEqual(base, breakdowns.cache_key(quick, "source"))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.cache = breakdowns.BreakdownCache(os.path.join(helpers.isolate(), "breakdowns.sqlite3"))

    def tearDown(self):
        self.cache.close()

    def test_short_recording_is_one_call_and_is_then_served_from_cache(self):
        with mock.patch.object(llm_client, "breakdown_summary", return_value=ANSWER) as summary:
            text, cached = breakdowns.run(CONFIG, "A short transcript.", cache=self.cache)
            self.assertEqual((text, cached), (ANSWER, False))
            self.assertEqual(summary.call_count, 1)
            again, cached = breakdowns.run(CONFIG, "A short transcript.", cache=self.cache)
            self.assertEqual((again, cached), (ANSWER, True))
            self.assertEqual(summary.call_count, 1)
            self.assertEqual(self.cache.count(), 1)

    def test_long_recording_is_condensed_then_synthesized(self):
        text = long_text()
        seen = {}
        pieces = []

        def fake_summary(config, source, on_delta=None, cancel=None):
            seen["source"] = source
            if on_delta:
                on_delta(ANSWER)
            return ANSWER

        with mock.patch.object(llm_client, "summarize_chunk", return_value="- part note") as chunk, mock.patch.object(
            llm_client, "breakdown_summary", side_effect=fake_summary
        ):
            result, cached = breakdowns.run(
                CONFIG, text, on_delta=pieces.append, on_progress=seen.setdefault, cache=self.cache
            )
        self.assertEqual(result, ANSWER)
        self.assertFalse(cached)
        self.assertGreater(chunk.call_count, 1)
        self.assertIn("Part 1 of", seen["source"])
        self.assertIn("- part note", seen["source"])
        self.assertEqual(pieces, [ANSWER])

    def test_refresh_bypasses_a_cached_answer(self):
        with mock.patch.object(llm_client, "breakdown_summary", return_value=ANSWER) as summary:
            breakdowns.run(CONFIG, "Short.", cache=self.cache)
            breakdowns.run(CONFIG, "Short.", cache=self.cache, refresh=True)
            self.assertEqual(summary.call_count, 2)

    def test_a_different_model_does_not_reuse_the_other_answer(self):
        other = dict(CONFIG, llm_model="acme-2")
        with mock.patch.object(llm_client, "breakdown_summary", return_value=ANSWER) as summary:
            breakdowns.run(CONFIG, "Short.", cache=self.cache)
            _text, cached = breakdowns.run(other, "Short.", cache=self.cache)
            self.assertFalse(cached)
            self.assertEqual(summary.call_count, 2)

    def test_empty_source_is_refused_before_any_request(self):
        with mock.patch.object(llm_client, "breakdown_summary") as summary:
            with self.assertRaises(llm_client.LLMError) as ctx:
                breakdowns.run(CONFIG, "   ", cache=self.cache)
            summary.assert_not_called()
        self.assertIn("nothing to break down", str(ctx.exception))

    def test_cancel_between_parts_stops_the_run(self):
        import threading

        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(llm_client, "summarize_chunk", return_value="- note") as chunk:
            with self.assertRaises(llm_client.Cancelled):
                breakdowns.run(CONFIG, long_text(), cancel=cancel, cache=self.cache)
            chunk.assert_not_called()


if __name__ == "__main__":
    unittest.main()
