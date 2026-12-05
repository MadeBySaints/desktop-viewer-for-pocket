import os
import queue
import unittest
from unittest import mock

import helpers

helpers.isolate()
helpers.install_tk_stub()

import content  # noqa: E402
import detail_cache
import library_index  # noqa: E402
import pocket_viewer as pv  # noqa: E402
import settings_store  # noqa: E402
import sync_client  # noqa: E402

RECORDINGS = [
    {"id": "A", "title": "Zebra", "recording_at": "2026-03-01T10:00:00Z", "duration": 100, "tags": ["work"]},
    {"id": "B", "title": "apple", "recording_at": "2026-01-01T10:00:00Z", "duration": 30, "tags": []},
    {"id": "C", "title": "mango", "recording_at": "2026-02-01T10:00:00Z", "duration": 600, "tags": ["Home"]},
]

DETAIL_A = {
    "id": "A",
    "transcript": {"text": "we discussed the lease renewal"},
    "summarizations": {
        "s": {
            "updatedAt": "2026-01-01T00:00:00Z",
            "processingStatus": "completed",
            "v2": {"summary": {"markdown": "summary of A"}, "mindMap": {"nodes": [{"label": "n"}]}},
        }
    },
}


class Var:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeText:
    """Just enough of tk.Text for the markdown renderer."""

    def __init__(self):
        self.value = ""
        self.tags = {}

    def configure(self, **kwargs):
        pass

    def delete(self, *args):
        self.value = ""

    def insert(self, index, text, tags=()):
        self.value += text

    def get(self, *args):
        return self.value

    def tag_configure(self, name, **kwargs):
        self.tags.setdefault(name, {}).update(kwargs)

    def tag_bind(self, *args, **kwargs):
        pass

    def tag_add(self, *args):
        pass

    def tag_remove(self, *args):
        pass

    def search(self, needle, start, stop, nocase=False):
        return ""

    def see(self, *args):
        pass

    def yview_moveto(self, value):
        pass


class StubSyncClient:
    """Enough of SyncClient for the cycle tests; requests are never sent."""

    def pull(self, since=0):
        return 0, {}

    def push(self, records):
        return 0, {}


class FakeCombobox:
    def __init__(self):
        self.values = None

    def configure(self, **kwargs):
        if "values" in kwargs:
            self.values = kwargs["values"]


class FakeTree:
    def __init__(self):
        self.rows = {}
        self.sel = ()
        self.headings = {}
        self.scrolled = None

    def delete(self, *items):
        for item in items:
            self.rows.pop(item, None)

    def get_children(self):
        return tuple(self.rows)

    def insert(self, parent, index, iid=None, values=(), tags=()):
        self.rows[iid] = (values, tags)

    def item(self, iid, **kwargs):
        values, tags = self.rows.get(iid, ((), ()))
        self.rows[iid] = (kwargs.get("values", values), kwargs.get("tags", tags))

    def move(self, iid, parent, index):
        if iid not in self.rows:
            return
        order = [key for key in self.rows if key != iid]
        order.insert(max(0, min(index, len(order))), iid)
        self.rows = {key: self.rows[key] for key in order}

    def exists(self, iid):
        return iid in self.rows

    def selection(self):
        return self.sel

    def selection_set(self, iids):
        self.sel = tuple(iids)

    def focus(self, *args):
        return ""

    def yview(self):
        return (0.0, 1.0)

    def yview_moveto(self, value):
        self.scrolled = value

    def heading(self, column, **kwargs):
        if "text" in kwargs:
            self.headings[column] = kwargs["text"]


_OPEN_STORES = []


def tearDownModule():
    """Close the per-test SQLite stores so the suite does not leak handles."""
    for store in _OPEN_STORES:
        try:
            store.close()
        except Exception:
            pass
    _OPEN_STORES.clear()


def make_viewer(recordings=None, records=None, show_hidden=False):
    view = pv.PocketViewer.__new__(pv.PocketViewer)
    view.tree = FakeTree()
    view.search_var = Var("")
    view.show_hidden_var = Var(show_hidden)
    view.recordings = recordings if recordings is not None else [dict(r) for r in RECORDINGS]
    view.local_data = {"version": 2, "lastSyncRev": 0, "records": records or {}}
    view.sort_column = "date"
    view.sort_reverse = True
    view._restoring_selection = False
    view.sync_client = None
    view.sync_busy = False
    view.sync_dirty = False
    view.last_sync_rev = 0
    view.sync_status_var = Var("")
    view.status_var = Var("")
    view.cache = detail_cache.DetailCache(os.path.join(helpers.isolate(), "cache.sqlite3"))
    view.index = library_index.LibraryIndex(os.path.join(helpers.isolate(), "index.sqlite3"))
    _OPEN_STORES.extend((view.cache, view.index))
    view.detail_cache = {}
    view._fetching = set()
    view.summary_text = FakeText()
    view.transcript_text = FakeText()
    view.mindmap_text = FakeText()
    view.raw_text = FakeText()
    view.notes_text = FakeText()
    view.tags_var = Var("")
    view.tag_pick = FakeCombobox()
    view.note_status_var = Var("")
    view.config_data = {}
    view.theme_name = "dark"
    view.fonts = dict(pv.DEFAULT_FONTS)
    view.count_var = Var("")
    view.font_size = 10
    view.text_widgets = [view.summary_text, view.transcript_text, view.mindmap_text, view.raw_text]
    view._mono_texts = set()
    view.tag_filter = FakeCombobox()
    view.tag_filter_var = Var(pv.ALL_TAGS)
    view.period_var = Var("Any time")
    view.chip_var = Var("")
    view.header_var = Var("")
    view.meta_var = Var("")
    view.preview_var = Var(False)
    view.preview_text = FakeText()
    view.conflicts = {}
    view._undo_stack = []
    view.note_dirty = False
    view._loading_note = False
    view._note_save_job = None
    view._note_recording_id = None
    view._hits = []
    view._hit_index = -1
    view._status_poll_job = None
    view._status_poll_tries = 0
    view._row_cache = {}
    view.focus_get = lambda: None
    view.client = None
    view.result_queue = queue.Queue()
    return view


class FilterTests(unittest.TestCase):
    def test_default_order_is_newest_first(self):
        view = make_viewer()
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["A", "C", "B"])

    def test_sorting_by_title_is_case_insensitive(self):
        view = make_viewer()
        view._sort_by("title")
        self.assertEqual(list(view.tree.rows), ["B", "C", "A"])

    def test_search_matches_cached_transcript(self):
        view = make_viewer()
        view.cache.save("A", DETAIL_A, "Zebra")
        view.search_var.set("lease renewal")
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["A"])
        self.assertIn("cached", view.status_var.get())

    def test_search_still_matches_pocket_tags_and_notes(self):
        view = make_viewer(records={"B": {"note": "renew the lease", "tags": ["legal"]}})
        view.search_var.set("legal")
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["B"])
        view.search_var.set("renew")
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["B"])

    def test_hidden_recordings_are_excluded_unless_requested(self):
        records = {"A": {"hidden": True, "hiddenAt": "2026-01-01T00:00:00.000000+00:00"}}
        view = make_viewer(records=records)
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["C", "B"])
        view.show_hidden_var.set(True)
        view._apply_filter()
        self.assertEqual(view.tree.rows["A"][1], ("hidden",))

    def test_selection_survives_a_rebuild(self):
        view = make_viewer()
        view._apply_filter()
        view.tree.selection_set(("C",))
        view._apply_filter()
        self.assertEqual(view.tree.selection(), ("C",))


class RenderTests(unittest.TestCase):
    def test_detail_renders_summary_transcript_and_breakdown(self):
        view = make_viewer()
        settings_store.set_breakdown(view.local_data, "A", "Key points: renew")
        view._render_detail("A", DETAIL_A)
        self.assertIn("summary of A", view.summary_text.value)
        self.assertIn("AI Breakdown", view.summary_text.value)
        self.assertIn("Key points: renew", view.summary_text.value)
        self.assertIn("lease renewal", view.transcript_text.value)
        # The mind map goes through the markdown renderer, so the bullet is
        # drawn rather than the literal "- " the payload holds.
        self.assertEqual(view.mindmap_text.value.strip(), "\u2022  n")

    def test_placeholder_states(self):
        view = make_viewer()
        view._render_detail("Z", {"id": "Z"})
        self.assertIn("not started", view.summary_text.value)
        self.assertEqual(view.transcript_text.value, "(no transcript)")

    def test_export_content_comes_from_the_payload_not_the_widgets(self):
        view = make_viewer()
        self.assertEqual(view._get_export_content("Summary"), "")
        view.cache.save("A", DETAIL_A, "Zebra")
        view.detail_cache["A"] = DETAIL_A
        view.tree.selection_set(("A",))
        settings_store.set_breakdown(view.local_data, "A", "breakdown text")
        summary = view._get_export_content("Summary")
        self.assertIn("summary of A", summary)
        self.assertIn("breakdown text", summary)
        self.assertEqual(view._get_export_content("Transcript").strip(), "we discussed the lease renewal")

    def test_export_title_uses_recording_title(self):
        view = make_viewer()
        view.tree.selection_set(("C",))
        self.assertEqual(view._default_export_title(), "mango")


class SyncCycleTests(unittest.TestCase):
    def test_kick_without_client_only_marks_dirty(self):
        view = make_viewer()
        view._kick_sync()
        self.assertTrue(view.sync_dirty)
        self.assertFalse(view.sync_busy)

    def test_kick_starts_one_cycle_and_clears_dirty(self):
        view = make_viewer()
        view.sync_client = StubSyncClient()
        view._start_sync_request = lambda *args: None
        view._kick_sync()
        self.assertTrue(view.sync_busy)
        self.assertFalse(view.sync_dirty)

    def test_edit_during_a_cycle_triggers_another_cycle(self):
        view = make_viewer()
        view.sync_client = StubSyncClient()
        view._start_sync_request = lambda *args: None
        view.sync_busy = True
        view._kick_sync()  # user saved while a cycle was running
        self.assertTrue(view.sync_dirty)
        self.assertTrue(view.sync_busy)

        view.sync_busy = False  # cycle finished
        view._maybe_start_sync()
        self.assertTrue(view.sync_busy)
        self.assertFalse(view.sync_dirty)


class LocalEditTests(unittest.TestCase):
    def test_restore_version_writes_and_timestamps(self):
        view = make_viewer()
        view._restore_version("A", {"note": "restored", "tags": ["t"]})
        record = view.local_data["records"]["A"]
        self.assertEqual(record["note"], "restored")
        self.assertEqual(record["tags"], ["t"])
        self.assertTrue(record["noteAt"])
        self.assertTrue(view.sync_dirty)

    def test_tag_rename_touches_every_recording(self):
        view = make_viewer()
        settings_store.set_note(view.local_data, "A", "", ["Legal"])
        settings_store.set_note(view.local_data, "B", "", ["legal"])
        view._apply_tag_rename("Legal", "legal")
        self.assertEqual(settings_store.get_note(view.local_data, "A")["tags"], ["legal"])
        self.assertEqual(settings_store.get_note(view.local_data, "B")["tags"], ["legal"])
        self.assertTrue(view.sync_dirty)


class AutosaveTests(unittest.TestCase):
    def test_switching_recordings_saves_the_pending_note(self):
        view = make_viewer()
        view.tree.selection_set(("A",))
        view._on_select(None)
        view.notes_text.value = "typed but not saved"
        view.note_dirty = True

        view.tree.selection_set(("B",))
        view._on_select(None)

        self.assertEqual(settings_store.get_note(view.local_data, "A")["note"], "typed but not saved")
        self.assertFalse(view.note_dirty)

    def test_explicit_save_without_changes_says_so(self):
        view = make_viewer()
        view.tree.selection_set(("A",))
        view._on_select(None)
        view._save_note()
        self.assertEqual(view.note_status_var.get(), "No changes to save.")


class UndoTests(unittest.TestCase):
    def test_undo_restores_hidden_state(self):
        view = make_viewer()
        view._set_hidden_many(["A"], True)
        self.assertTrue(settings_store.is_hidden(view.local_data, "A"))
        view._undo_last()
        self.assertFalse(settings_store.is_hidden(view.local_data, "A"))

    def test_undo_restores_a_note_edit(self):
        view = make_viewer()
        view.tree.selection_set(("A",))
        view._on_select(None)
        view.notes_text.value = "changed"
        view.note_dirty = True
        view._save_note()
        self.assertEqual(settings_store.get_note(view.local_data, "A")["note"], "changed")
        view._undo_last()
        self.assertEqual(settings_store.get_note(view.local_data, "A")["note"], "")


class ConflictTests(unittest.TestCase):
    def test_a_merge_that_replaces_local_edits_can_be_reverted(self):
        mine = dict(
            sync_client.blank_record(), note="mine", noteAt="2026-11-01T00:00:00.000000+00:00"
        )
        theirs = dict(
            sync_client.blank_record(), note="theirs", noteAt="2026-11-02T00:00:00.000000+00:00"
        )
        view = make_viewer(records={"A": mine})
        view._merge_pulled({"A": theirs}, 7)

        self.assertIn("A", view.conflicts)
        self.assertEqual(settings_store.get_note(view.local_data, "A")["note"], "theirs")

        view._restore_conflict("A")
        self.assertEqual(settings_store.get_note(view.local_data, "A")["note"], "mine")
        self.assertNotIn("A", view.conflicts)

    def test_a_merge_with_no_local_edits_is_not_a_conflict(self):
        theirs = dict(
            sync_client.blank_record(), note="from server", noteAt="2026-11-02T00:00:00.000000+00:00"
        )
        view = make_viewer()
        view._merge_pulled({"A": theirs}, 3)
        self.assertEqual(view.conflicts, {})


class BulkAndFilterTests(unittest.TestCase):
    def test_tag_filter_narrows_the_list(self):
        view = make_viewer(records={"A": dict(sync_client.blank_record(), tags=["work"])})
        view.tag_filter_var.set("work")
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), ["A"])

    def test_period_filter_excludes_older_recordings(self):
        view = make_viewer()
        view.period_var.set("Last 30 days")
        view._apply_filter()
        self.assertEqual(list(view.tree.rows), [])

    def test_bulk_tag_and_hide_apply_to_the_whole_selection(self):
        view = make_viewer()
        view.tree.selection_set(("A", "B"))
        view._apply_bulk_tag("legal")
        self.assertEqual(settings_store.get_note(view.local_data, "A")["tags"], ["legal"])
        self.assertEqual(settings_store.get_note(view.local_data, "B")["tags"], ["legal"])

        view._set_hidden_many(("A", "B"), True)
        self.assertTrue(settings_store.is_hidden(view.local_data, "A"))
        self.assertTrue(settings_store.is_hidden(view.local_data, "B"))


class FakeButton:
    def configure(self, **_kwargs):
        pass


class BreakdownPersistenceTests(unittest.TestCase):
    """A cache hit must not look like a fresh answer to the save path."""

    def _view(self, breakdown):
        view = make_viewer(records={"A": {"breakdown": breakdown}})
        view.breakdown_cancel_btn = FakeButton()
        return view

    def test_loading_a_cached_breakdown_does_not_rewrite_the_store(self):
        view = self._view("cached text")
        saved = []
        with mock.patch.object(settings_store, "save_data", lambda data: saved.append("save")), mock.patch.object(
            view, "_kick_sync", lambda: saved.append("sync")
        ):
            view._finish_breakdown(("breakdown_done", "A", "cached text", True))
        self.assertEqual(saved, [])
        self.assertIn("Loaded", view.status_var.get())

    def test_changed_text_is_saved_even_on_a_cache_hit(self):
        view = self._view("old text")
        saved = []
        with mock.patch.object(settings_store, "save_data", lambda data: saved.append("save")), mock.patch.object(
            view, "_kick_sync", lambda: saved.append("sync")
        ):
            view._finish_breakdown(("breakdown_done", "A", "new text", True))
        self.assertEqual(saved, ["save", "sync"])
        self.assertEqual(view.local_data["records"]["A"]["breakdown"], "new text")

    def test_a_cancelled_run_saves_nothing(self):
        view = self._view("kept")
        with mock.patch.object(settings_store, "save_data") as save_data:
            view._finish_breakdown(("breakdown_cancelled", "A"))
        save_data.assert_not_called()
        self.assertEqual(view.local_data["records"]["A"]["breakdown"], "kept")


if __name__ == "__main__":
    unittest.main()
