import os
import unittest

import helpers

helpers.isolate()

import library_export  # noqa: E402
import settings_store  # noqa: E402

DETAIL = {
    "id": "r1",
    "transcript": {"text": "transcript body"},
    "summarizations": {
        "s": {
            "updatedAt": "2026-01-01T00:00:00Z",
            "processingStatus": "completed",
            "v2": {"summary": {"markdown": "summary body"}, "mindMap": {"nodes": [{"label": "node"}]}},
        }
    },
}


class LibraryExportTests(unittest.TestCase):
    def setUp(self):
        self.root = helpers.isolate()
        self.data = settings_store.load_data()
        settings_store.set_note(self.data, "r1", "my private note", ["keep"])
        settings_store.set_hidden(self.data, "hidden-1", True)

    def _export(self, details, recordings=None, include_hidden=False, errors=()):
        def get_detail(recording_id):
            if recording_id in errors:
                raise RuntimeError("boom")
            return details.get(recording_id, {"id": recording_id})

        return library_export.export_library(
            recordings
            or [
                {"id": "r1", "title": "Lease / March", "recording_at": "2026-03-01T10:00:00Z"},
                {"id": "r2", "title": "Second", "recording_at": "2026-03-02T10:00:00Z"},
                {"id": "hidden-1", "title": "Hidden one", "recording_at": "2026-03-03T10:00:00Z"},
            ],
            get_detail,
            self.data,
            self.root,
            include_hidden=include_hidden,
        )

    def test_exports_folders_files_and_index(self):
        folder, written, failed, files = self._export({"r1": DETAIL})
        self.assertEqual(failed, 0)
        self.assertEqual(written, 2)  # hidden recording skipped
        self.assertTrue(os.path.isdir(folder))

        names = os.listdir(folder)
        self.assertIn("index.md", names)
        self.assertIn("index.html", names)
        subfolders = [n for n in names if n not in ("index.md", "index.html")]
        lease = next(n for n in subfolders if "Lease" in n)
        # "/" is not a legal filename character and must be stripped.
        self.assertNotIn("/", lease)

        exported = os.path.join(folder, lease)
        self.assertEqual(helpers.read_text(os.path.join(exported, "transcript.txt")).strip(),
                         "transcript body")
        self.assertEqual(helpers.read_text(os.path.join(exported, "notes.md")).strip(),
                         "Tags: keep\n\nmy private note")
        self.assertIn("summary body", helpers.read_text(os.path.join(exported, "summary.md")))

        index = helpers.read_text(os.path.join(folder, "index.md"))
        self.assertIn("Lease / March", index)
        self.assertIn("2 recording(s)", index)

    def test_hidden_recordings_can_be_included(self):
        _folder, written, _failed, _files = self._export({}, include_hidden=True)
        self.assertEqual(written, 3)

    def test_fetch_failures_are_counted_not_fatal(self):
        folder, written, failed, _files = self._export({"r1": DETAIL}, errors=("r2",))
        self.assertEqual(failed, 1)
        self.assertEqual(written, 1)
        self.assertIn("1 recording(s) could not be exported", helpers.read_text(os.path.join(folder, "index.md")))

    def test_raw_payload_is_always_exported(self):
        # Even a recording with no summary/transcript yet contributes raw.json,
        # so a library export doubles as a complete machine-readable backup.
        folder, written, _failed, files = self._export({})
        self.assertEqual(written, 2)
        # raw.json for both recordings, plus notes.md for the one with a note.
        self.assertEqual(files, 3)
        subfolder = next(
            os.path.join(folder, name)
            for name in os.listdir(folder)
            if name not in ("index.md", "index.html")
        )
        self.assertTrue(os.path.exists(os.path.join(subfolder, "raw.json")))
        self.assertFalse(os.path.exists(os.path.join(subfolder, "transcript.txt")))

    def test_index_html_renders_markdown_and_links_the_files(self):
        folder, *_ = self._export({"r1": DETAIL})
        page = helpers.read_text(os.path.join(folder, "index.html"))
        self.assertIn("<!doctype html>", page)
        self.assertIn("Lease / March", page)
        self.assertIn("summary body", page)
        self.assertIn("my private note", page)
        self.assertIn("transcript.txt", page)

    def test_second_export_does_not_overwrite_the_first(self):
        first, *_ = self._export({"r1": DETAIL})
        second, *_ = self._export({"r1": DETAIL})
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.isdir(first) and os.path.isdir(second))


if __name__ == "__main__":
    unittest.main()
