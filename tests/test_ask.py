import unittest

import helpers

helpers.isolate()

import ask  # noqa: E402


def passage(recording_id, text, heading="Lease call", kind="transcript", date="2026-02-01"):
    return {
        "recording_id": recording_id,
        "text": text,
        "heading": heading,
        "kind": kind,
        "recorded_at": date,
        "snippet": text[:40],
    }


class SelectionTests(unittest.TestCase):
    def test_at_most_two_passages_per_recording(self):
        passages = [passage("r1", f"chunk {n} " + "x" * 50) for n in range(6)]
        chosen = ask.select_passages(passages)
        self.assertEqual(len(chosen), 2)

    def test_context_char_budget_is_respected(self):
        passages = [passage(f"r{n}", "y" * 500) for n in range(10)]
        chosen = ask.select_passages(passages, max_chars=1200)
        self.assertLessEqual(sum(len(p["text"]) for p in chosen), 1200)
        self.assertTrue(chosen)

    def test_empty_passages_are_skipped(self):
        chosen = ask.select_passages([passage("r1", "   "), passage("r2", "real text")])
        self.assertEqual([p["recording_id"] for p in chosen], ["r2"])


class PromptTests(unittest.TestCase):
    def test_prompt_numbers_the_excerpts_with_title_and_date(self):
        prompt = ask.build_prompt("When does the rent go up?", [passage("r1", "Rent +4% in March.")])
        self.assertIn("Question: When does the rent go up?", prompt)
        self.assertIn("[1] Lease call (2026-02-01)", prompt)
        self.assertIn("Rent +4% in March.", prompt)

    def test_system_rules_forbid_outside_knowledge(self):
        self.assertIn("Answer from the excerpts only", ask.ASK_SYSTEM)
        self.assertIn("[2]", ask.ASK_SYSTEM)

    def test_citations_are_listed_for_the_ui(self):
        rows = ask.citations([passage("r1", "a"), passage("r2", "b", heading="Hiring")])
        self.assertEqual([row["number"] for row in rows], [1, 2])
        self.assertEqual(rows[1]["heading"], "Hiring")


class CitationParsingTests(unittest.TestCase):
    def test_cited_numbers_are_unique_and_ordered(self):
        self.assertEqual(ask.cited_numbers("Rent rises [2] and legal signs [1], see [2]."), [2, 1])

    def test_plain_answer_drops_markers(self):
        self.assertEqual(ask.plain_answer("Rent rises [2]."), "Rent rises .")


if __name__ == "__main__":
    unittest.main()
