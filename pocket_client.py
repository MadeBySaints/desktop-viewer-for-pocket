"""Thin wrapper around the Pocket AI public REST API.

Base URL confirmed live: https://public.heypocketai.com/api/v1/public
Auth: Authorization: Bearer <api key>
"""
import json
import urllib.request
import urllib.error
import urllib.parse

BASE_URL = "https://public.heypocketai.com/api/v1/public"


class PocketAPIError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class PocketClient:
    def __init__(self, api_key):
        if not api_key:
            raise ValueError("PocketClient requires a non-empty api_key")
        self.api_key = api_key

    def _get(self, path, params=None):
        url = f"{BASE_URL}{path}"
        if params:
            query = "&".join(f"{k}={urllib.parse.quote(str(v))}" for k, v in params.items())
            url = f"{url}?{query}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise PocketAPIError(e.code, body) from None
        except urllib.error.URLError as e:
            raise PocketAPIError(0, str(e.reason)) from None

    def list_recordings(self, page=1, limit=50):
        return self._get("/recordings", {"page": page, "limit": limit})

    def list_all_recordings(self, page_size=50, progress_cb=None):
        """Fetch every page and return the combined list of recording summaries."""
        all_items = []
        page = 1
        while True:
            resp = self.list_recordings(page=page, limit=page_size)
            items = resp.get("data", [])
            all_items.extend(items)
            pagination = resp.get("pagination", {})
            if progress_cb:
                progress_cb(len(all_items), pagination.get("total", len(all_items)))
            if not pagination.get("has_more"):
                break
            page += 1
        return all_items

    def get_recording(self, recording_id):
        resp = self._get(f"/recordings/{recording_id}")
        return resp.get("data", {})
