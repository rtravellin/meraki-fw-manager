"""Minimal Meraki Dashboard API v1 client. Stdlib only.

Handles two production quirks of the Meraki API:
- api.meraki.com 302/308-redirects org-scoped calls to the shard host, and
  naive clients drop the Authorization header on the cross-host hop. urllib's
  redirect handler re-sends headers, but we pin the shard base after the first
  redirect to save a round trip per call.
- 429 rate limiting with Retry-After.

The key is read from the MERAKI_API_KEY environment variable.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://api.meraki.com/api/v1"


def _meraki_host(netloc):
    host = netloc.split("@")[-1].rsplit(":", 1)[0].lower()
    return host == "meraki.com" or host.endswith(".meraki.com")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow the api.meraki.com -> shard redirect, but never re-send the
    Authorization header to a non-Meraki host. urllib copies request headers
    (incl. auth) onto the redirected request regardless of host, so a redirect
    to an attacker-controlled host would otherwise leak the API key."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _meraki_host(urllib.parse.urlparse(newurl).netloc):
            raise urllib.error.HTTPError(
                newurl, code, f"refusing redirect to non-Meraki host: {newurl}",
                headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect)


class MerakiError(Exception):
    def __init__(self, status, body, path):
        self.status = status
        self.body = body
        self.path = path
        super().__init__(f"HTTP {status} on {path}: {str(body)[:200]}")


class MerakiClient:
    def __init__(self, api_key=None, base=None):
        self.api_key = api_key or os.environ.get("MERAKI_API_KEY")
        if not self.api_key:
            raise RuntimeError(
                "MERAKI_API_KEY not set. Run via: "
                "MERAKI_API_KEY=<key> python3 server.py"
            )
        self.base = base or DEFAULT_BASE

    def _request(self, method, path, body=None, retries=5):
        url = self.base + path
        for _ in range(retries):
            data = json.dumps(body).encode() if body is not None else None
            req = urllib.request.Request(
                url,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "meraki-fw-manager/1.0.0",
                },
            )
            try:
                with _opener.open(req, timeout=60) as r:
                    # Pin the shard base once we learn it (r.url reflects redirects).
                    final = urllib.parse.urlparse(r.url)
                    self.base = f"{final.scheme}://{final.netloc}/api/v1"
                    raw = r.read()
                    return json.loads(raw) if raw.strip() else None
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    time.sleep(int(e.headers.get("Retry-After", "2")))
                    continue
                try:
                    err_body = json.loads(e.read())
                except Exception:
                    err_body = None
                raise MerakiError(e.code, err_body, path) from None
        raise MerakiError(429, "rate limited after retries", path)

    def get(self, path):
        return self._request("GET", path)

    def put(self, path, body):
        return self._request("PUT", path, body)

    def post(self, path, body):
        return self._request("POST", path, body)

    def get_paginated(self, path, per_page=1000):
        """Follow perPage/startingAfter pagination, return combined list."""
        sep = "&" if "?" in path else "?"
        items = []
        page_path = f"{path}{sep}perPage={per_page}"
        while True:
            batch = self.get(page_path)
            if not isinstance(batch, list):
                return batch
            items.extend(batch)
            if len(batch) < per_page:
                return items
            last = batch[-1]
            cursor = last.get("id") or last.get("serial")
            if not cursor:
                return items
            page_path = f"{path}{sep}perPage={per_page}&startingAfter={urllib.parse.quote(str(cursor))}"
