"""Turn ranked passages into a grounded question-answering prompt.

Kept separate from `library_index.py` (retrieval) and `llm_client.py`
(transport) so the part that decides what the model is allowed to see can be
read, tested and tuned on its own.
"""
import re

MAX_CONTEXT_CHARS = 14000
MAX_PASSAGES = 10
MAX_PER_RECORDING = 2

ASK_SYSTEM = """You answer questions about a person's own voice recordings, using only the excerpts provided. These rules are not optional:
1. Answer from the excerpts only. Never use outside knowledge and never invent a fact, name, date or number.
2. Cite the excerpt you used for each claim with its number in square brackets, like [2].
3. If the excerpts do not contain the answer, say plainly that you could not find it in the recordings, and name the closest thing that was found.
4. Be concise: at most 200 words, plain prose or short bullets. No greeting, no closing offer, no code fences.
5. Keep names, numbers, dates and product names exactly as written.
6. Write in the same language as the question."""

QUESTION_TASK = """Question: {question}

Excerpts from the user's Pocket recordings, numbered:
{context}

Answer the question using only these excerpts, citing them by number."""


def select_passages(passages, max_chars=MAX_CONTEXT_CHARS, max_passages=MAX_PASSAGES):
    """Pick passages that fit the context budget, at most two per recording.

    A question usually touches one topic in one or two recordings; without the
    per-recording cap a single long transcript would fill the whole window.
    """
    chosen = []
    per_recording = {}
    used = 0
    for passage in passages or []:
        recording_id = str(passage.get("recording_id") or "")
        text = passage.get("text") or ""
        if not recording_id or not text.strip():
            continue
        if per_recording.get(recording_id, 0) >= MAX_PER_RECORDING:
            continue
        if used + len(text) > max_chars and chosen:
            continue
        chosen.append(passage)
        per_recording[recording_id] = per_recording.get(recording_id, 0) + 1
        used += len(text)
        if len(chosen) >= max_passages:
            break
    return chosen


def _label(passage, number):
    heading = (passage.get("heading") or "").strip()
    date = (passage.get("recorded_at") or "")[:10]
    parts = [f"[{number}]"]
    if heading:
        parts.append(heading)
    if date:
        parts.append(f"({date})")
    return " ".join(parts)


def build_context(passages):
    blocks = []
    for number, passage in enumerate(passages, 1):
        blocks.append(f"{_label(passage, number)}\n{(passage.get('text') or '').strip()}")
    return "\n\n".join(blocks)


def build_prompt(question, passages):
    """The user-turn prompt for a grounded answer, with numbered excerpts."""
    question = (question or "").strip()
    return QUESTION_TASK.format(question=question, context=build_context(passages))


def citations(passages):
    """What the UI lists under an answer: one row per excerpt the model saw."""
    return [
        {
            "number": number,
            "recording_id": str(passage.get("recording_id") or ""),
            "heading": passage.get("heading") or "",
            "kind": passage.get("kind") or "",
            "recorded_at": passage.get("recorded_at") or "",
            "snippet": passage.get("snippet") or (passage.get("text") or "")[:170],
            "text": passage.get("text") or "",
        }
        for number, passage in enumerate(passages, 1)
    ]


_CITATION = re.compile(r"\[(\d{1,2})\]")
_BOLD_HEADING = re.compile(r"\*\*(.+?)\*\*")


def cited_numbers(answer):
    """Which excerpt numbers an answer actually used, in first-use order."""
    seen = []
    for match in _CITATION.finditer(answer or ""):
        number = int(match.group(1))
        if number not in seen:
            seen.append(number)
    return seen


def plain_answer(answer):
    """Strip the citation markers for text fields (clipboard, notification)."""
    return _CITATION.sub("", answer or "").strip()
