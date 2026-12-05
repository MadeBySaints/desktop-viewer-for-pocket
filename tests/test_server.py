import json
import os
import subprocess
import unittest
import urllib.request

import helpers

TOKEN = "test-token-0123456789abcdef"
OTHER_TOKEN = "second-token-0123456789abcd"


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    proc.stdout.close()


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = os.path.join(helpers.isolate(), "sync.sqlite3")
        cls.proc, cls.port = helpers.start_sync_server(
            cls.db, TOKEN, SYNC_TOKENS=f"laptop:{OTHER_TOKEN}"
        )

    @classmethod
    def tearDownClass(cls):
        stop(cls.proc)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def request(self, method, path, payload=None, token=TOKEN, raw=None):
        data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, None

    def record(self, note="", tags=None, note_at=None, hidden=False, hidden_at=None, breakdown="", breakdown_at=None):
        return {
            "hidden": hidden,
            "hiddenAt": hidden_at,
            "note": note,
            "tags": tags or [],
            "noteAt": note_at,
            "breakdown": breakdown,
            "breakdownAt": breakdown_at,
        }

    # -- tests --
    def test_health_is_open(self):
        with urllib.request.urlopen(f"{self.base}/healthz", timeout=5) as response:
            self.assertEqual(json.loads(response.read()), {"ok": True})

    def test_auth_required(self):
        status, _ = self.request("GET", "/v1/sync?since=0", token="wrong-but-long-enough-token")
        self.assertEqual(status, 401)
        status, _ = self.request("GET", "/v1/sync?since=0", token="short")
        self.assertEqual(status, 401)

    def test_both_tokens_work_and_are_labelled(self):
        status, _ = self.request("GET", "/v1/sync?since=0", token=OTHER_TOKEN)
        self.assertEqual(status, 200)
        status, body = self.request("GET", "/v1/devices")
        self.assertEqual(status, 200)
        labels = {device["label"] for device in body["devices"]}
        self.assertEqual(labels, {"default", "laptop"})

    def test_push_then_pull_and_incremental(self):
        status, body = self.request("POST", "/v1/sync", {"records": {"r-pull": self.record("hello", ["t"])}})
        self.assertEqual(status, 200)
        rev = body["rev"]
        self.assertGreater(rev, 0)

        status, pulled = self.request("GET", "/v1/sync?since=0")
        self.assertEqual(pulled["records"]["r-pull"]["note"], "hello")

        status, nothing = self.request("GET", f"/v1/sync?since={rev}")
        self.assertEqual(nothing["records"], {})
        self.assertEqual(nothing["rev"], rev)

    def test_field_level_merge_on_the_server(self):
        self.request("POST", "/v1/sync", {"records": {"r-merge": self.record(
            hidden=True, hidden_at="2026-11-02T00:00:00.000000+00:00")}})
        status, body = self.request("POST", "/v1/sync", {"records": {"r-merge": self.record(
            note="edited elsewhere", note_at="2026-11-03T00:00:00.000000+00:00")}})
        merged = body["records"]["r-merge"]
        self.assertTrue(merged["hidden"])
        self.assertEqual(merged["note"], "edited elsewhere")

    def test_history_keeps_previous_versions(self):
        self.request("POST", "/v1/sync", {"records": {"r-hist": self.record("first", ["a"], "2026-11-01T00:00:00.000000+00:00")}})
        self.request("POST", "/v1/sync", {"records": {"r-hist": self.record("second", ["a"], "2026-11-02T00:00:00.000000+00:00")}})
        status, body = self.request("GET", "/v1/history?recording_id=r-hist")
        self.assertEqual(status, 200)
        self.assertTrue(body["versions"], "expected at least one previous version")
        self.assertEqual(body["versions"][0]["record"]["note"], "first")

    def test_history_requires_recording_id(self):
        status, _ = self.request("GET", "/v1/history")
        self.assertEqual(status, 400)

    def test_history_limit_is_respected(self):
        for index in range(12):
            self.request("POST", "/v1/sync", {"records": {"r-many": self.record(
                note=f"v{index}", note_at=f"2026-11-{index + 1:02d}T00:00:00.000000+00:00")}})
        status, body = self.request("GET", "/v1/history?recording_id=r-many&limit=3")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["versions"]), 3)

    def test_validation_errors(self):
        status, _ = self.request("POST", "/v1/sync", raw=b"not json")
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/v1/sync", {"nope": True})
        self.assertEqual(status, 400)
        status, _ = self.request("GET", "/v1/sync?since=abc")
        self.assertEqual(status, 400)
        status, _ = self.request("GET", "/unknown")
        self.assertEqual(status, 404)

    def test_oversized_body_gets_413_not_a_dropped_connection(self):
        status, _ = self.request("POST", "/v1/sync", raw=b"x" * (3 * 1024 * 1024))
        self.assertEqual(status, 413)

    def test_client_history_contract_with_quoted_ids(self):
        # Exercises SyncClient rather than raw HTTP, including URL quoting for
        # recording ids that contain reserved characters.
        from sync_client import SyncClient

        client = SyncClient(self.base, TOKEN)
        base_record = {"hidden": False, "hiddenAt": None, "tags": [], "breakdown": "", "breakdownAt": None}
        client.push({"r/with/slashes": dict(base_record, note="v1", noteAt="2026-11-01T00:00:00.000000+00:00")})
        client.push({"r/with/slashes": dict(base_record, note="v2", noteAt="2026-11-02T00:00:00.000000+00:00")})
        versions = client.history("r/with/slashes")
        self.assertTrue(versions)
        self.assertEqual(versions[0]["record"]["note"], "v1")

    def test_unknown_fields_survive_a_round_trip(self):
        record = self.record("note", ["a"])
        record["futureField"] = {"nested": 1}
        self.request("POST", "/v1/sync", {"records": {"r-future": record}})
        _status, pulled = self.request("GET", "/v1/sync?since=0")
        self.assertEqual(pulled["records"]["r-future"]["futureField"], {"nested": 1})


class ServerRestartTests(unittest.TestCase):
    def test_data_survives_a_restart(self):
        db = os.path.join(helpers.isolate(), "sync.sqlite3")
        record = {
            "hidden": False,
            "hiddenAt": None,
            "note": "persisted",
            "tags": [],
            "noteAt": "2026-11-01T00:00:00.000000+00:00",
            "breakdown": "",
            "breakdownAt": None,
        }

        proc, port = helpers.start_sync_server(db, TOKEN)
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/sync",
                data=json.dumps({"records": {"r": record}}).encode(),
                method="POST",
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            )
            urllib.request.urlopen(request, timeout=10).close()
        finally:
            stop(proc)

        proc, port = helpers.start_sync_server(db, TOKEN)
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/sync?since=0",
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                body = json.loads(response.read())
            self.assertEqual(body["records"]["r"]["note"], "persisted")
        finally:
            stop(proc)


if __name__ == "__main__":
    unittest.main()
