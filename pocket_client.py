"""Thin wrapper around the Pocket AI public REST API.

Base URL confirmed live: https://public.heypocketai.com/api/v1/public
Auth: Authorization: Bearer <api key>
"""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://public.heypocketai.com/api/v1/public"
TIMEOUT = 30


class PocketAPIError(RuntimeError):
    def __init__(self, status, message):
        # status 0 means "never got an HTTP response" (offline, DNS, timeout),
        # so there's no meaningful status code to show the user.
        super().__init__(message if not status else f"HTTP {status}: {message}")
        self.status = status


def _describe_http_error(status, body):
    """Turn Pocket's error body into something a user can act on."""
    if status in (401, 403):
        hint = "Pocket rejected the API key. Check it under File > Settings."
    elif status == 404:
        hint = "Not found — that recording may have been deleted in Pocket."
    elif status == 429:
        hint = "Pocket is rate limiting requests. Try again in a minute."
    elif status >= 500:
        hint = "Pocket's API had a server error. Try again shortly."
    else:
        hint = "Request failed."
    body = (body or "").strip()
    return f"{hint} ({body[:200]})" if body else hint


class PocketClient:
    def __init__(self, api_key):
        if not api_key:
            raise ValueError("PocketClient requires a non-empty api_key")
        self.api_key = api_key

    def _get_json(self, path, params=None):
        url = f"{BASE_URL}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.api_key}"})
        raw = self._request(req)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise PocketAPIError(0, "Pocket returned a response that wasn't JSON. Try again.") from None

    @staticmethod
    def _request(req, timeout=TIMEOUT, retries=1):
        """Perform a GET, retrying once on transient network failures.

        HTTP errors are raised immediately (retrying a 401 won't help), and the
        raw body is decoded here so a non-JSON error page can't escape as a
        confusing UnicodeDecodeError deeper in the call stack.
        """
        last_error = None
        for _ in range(retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")
                raise PocketAPIError(e.code, _describe_http_error(e.code, body)) from None
            except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
                last_error = getattr(e, "reason", e)
        raise PocketAPIError(0, f"Couldn't reach Pocket ({last_error}). Check your connection.") from None

    def list_recordings(self, page=1, limit=50):
        return self._get_json("/recordings", {"page": page, "limit": limit})

    def list_all_recordings(self, page_size=50, progress_cb=None):
        """Fetch every page and return the combined list of recording summaries."""
        all_items = []
        page = 1
        while True:
            resp = self.list_recordings(page=page, limit=page_size)
            items = resp.get("data") or []
            if not isinstance(items, list):
                raise PocketAPIError(0, "Unexpected response shape from Pocket's recordings endpoint.")
            all_items.extend(items)
            pagination = resp.get("pagination") or {}
            if progress_cb:
                progress_cb(len(all_items), pagination.get("total", len(all_items)))
            if not pagination.get("has_more"):
                break
            page += 1
        return all_items

    def ping(self):
        """One cheap authenticated call, so Settings can prove a key works
        without pulling the whole library."""
        self.list_recordings(page=1, limit=1)
        return True

    def get_recording(self, recording_id):
        resp = self._get_json(f"/recordings/{urllib.parse.quote(str(recording_id), safe='')}")
        return resp.get("data") or {}
