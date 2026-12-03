"""Thin REST client for the Keenable API (search, fetch, Time Machine, monitors).

Docs: https://docs.keenable.ai  (OpenAPI: https://docs.keenable.ai/api-reference/openapi.json)

Features:
- retries on 429 (honours Retry-After) and 5xx with backoff
- stops immediately on 402 (out of credits) and 403 (feature not enabled)
- optional on-disk cache so the hackathon demo never depends on a live call
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

BASE_URL = os.getenv("KEENABLE_BASE_URL", "https://api.keenable.ai")


class KeenableError(Exception):
    def __init__(self, status: int, body: Any):
        self.status, self.body = status, body
        super().__init__(f"Keenable {status}: {body}")


class Keenable:
    def __init__(
        self,
        api_key: str | None = None,
        cache_dir: str | None = None,
        cache_ttl_s: int = 6 * 3600,
        timeout_s: float = 90,
    ):
        self.api_key = api_key or os.environ["KEENABLE_API_KEY"]
        self.http = httpx.Client(
            base_url=BASE_URL,
            timeout=timeout_s,
            headers={"X-API-Key": self.api_key, "Content-Type": "application/json"},
        )
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl_s = cache_ttl_s
        # optional spend hooks (see wallets.py): before_call may raise to block a paid call,
        # after_call receives the response (which carries Keenable's `usage.cost`)
        self.before_call = None
        self.after_call = None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ core
    def _request(self, method: str, path: str, body: dict | None = None,
                 params: dict | None = None, cache: bool = False,
                 headers: dict | None = None, retries: int = 4) -> dict:
        key = None
        if cache and self.cache_dir:
            raw = json.dumps([method, path, body, params], sort_keys=True)
            key = self.cache_dir / (hashlib.sha256(raw.encode()).hexdigest()[:24] + ".json")
            if key.exists() and (time.time() - key.stat().st_mtime) < self.cache_ttl_s:
                return json.loads(key.read_text())

        if self.before_call:
            try:
                self.before_call(method, path)
            except Exception as e:  # budget guard said no
                raise KeenableError(402, {"budget": str(e)}) from e
        delay = 1.0
        for attempt in range(retries + 1):
            r = self.http.request(method, path, json=body, params=params, headers=headers)
            if r.status_code < 400:
                data = r.json() if r.content else {}
                if key:
                    key.write_text(json.dumps(data))
                if self.after_call:
                    try:
                        self.after_call(method, path, data)
                    except Exception as e:  # never lose a result over bookkeeping
                        print(f"[keenable] spend hook failed: {e}")
                return data
            try:
                err = r.json()
            except ValueError:
                err = r.text
            if r.status_code in (400, 401, 402, 403, 404, 409) or attempt == retries:
                raise KeenableError(r.status_code, err)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After", delay)))
            else:  # 5xx
                time.sleep(delay)
            delay *= 2
        raise RuntimeError("unreachable")

    # ---------------------------------------------------------------- search
    def search(self, query: str, max_results: int = 10, snippet_max_length: int | None = None,
               cache: bool = True) -> dict:
        body: dict[str, Any] = {"query": query, "max_results": max_results}
        if snippet_max_length:
            body["snippet_max_length"] = snippet_max_length
        return self._request("POST", "/v1/search", body, cache=cache)

    # ----------------------------------------------------------------- fetch
    def fetch(self, urls: list[str], prompt: str | None = None, schema: dict | None = None,
              max_chars: int | None = None, max_age_hours: float | None = None,
              cache: bool = True) -> dict:
        """POST /v1/fetch. `schema` -> each result gets a `structured` object.
        max_age_hours=0 forces a live read of the page."""
        content: dict[str, Any] = {}
        if prompt:
            content["prompt"] = prompt
        if schema:
            content["schema"] = schema
        if max_chars:
            content["max_chars"] = max_chars
        body: dict[str, Any] = {"urls": urls[:20]}
        if content:
            body["content"] = content
        if max_age_hours is not None:
            body["retrieval"] = {"max_age_hours": max_age_hours}
        return self._request("POST", "/v1/fetch", body, cache=cache)

    # ---------------------------------------------------------- time machine
    def tm_versions(self, url: str, frm: str | None = None, to: str | None = None,
                    collapse: str = "week", limit: int = 100, cache: bool = True) -> dict:
        body: dict[str, Any] = {"url": url, "collapse": collapse, "limit": limit}
        if frm:
            body["from"] = frm
        if to:
            body["to"] = to
        return self._request("POST", "/v1/time-machine/versions", body, cache=cache)

    def tm_fetch(self, urls: list[str], as_of: str | None = None, max_chars: int = 50_000,
                 cache: bool = True) -> dict:
        body: dict[str, Any] = {"urls": urls[:10], "content": {"max_chars": max_chars}}
        if as_of:
            body["as_of"] = as_of
        return self._request("POST", "/v1/time-machine/fetch", body, cache=cache)

    def tm_search(self, query: str, as_of: str, max_results: int = 10,
                  include_domain: str | None = None, cache: bool = True) -> dict:
        body: dict[str, Any] = {"query": query, "as_of": as_of, "max_results": max_results}
        if include_domain:
            body["include_domains"] = [include_domain]
        return self._request("POST", "/v1/time-machine/search", body, cache=cache)

    # -------------------------------------------------------------- monitors
    def create_page_monitor(self, url: str, watch_for: str, webhook_url: str | None = None,
                            interval: str = "1h", sensitivity: str = "meaningful",
                            metadata: dict[str, str] | None = None, name: str | None = None,
                            idempotency_key: str | None = None) -> dict:
        body: dict[str, Any] = {
            "type": "page",
            "page": {"url": url, "watch_for": watch_for, "sensitivity": sensitivity},
            "schedule": {"type": "interval", "value": interval},
        }
        if webhook_url:
            body["webhook"] = {"url": webhook_url}
        if metadata:
            body["metadata"] = metadata
        if name:
            body["name"] = name[:200]
        hdrs = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self._request("POST", "/v1/monitors", body, headers=hdrs)

    def create_topic_monitor(self, query: str, include_domains: list[str] | None = None,
                             cron: str = "0 9 * * *", timezone: str = "Europe/Helsinki",
                             webhook_url: str | None = None, max_results: int = 20,
                             metadata: dict[str, str] | None = None, name: str | None = None,
                             output_schema: dict | None = None,
                             idempotency_key: str | None = None) -> dict:
        """Watch the web for NEW pages on a topic, e.g. 'Nike running shoes launch'."""
        body: dict[str, Any] = {
            "search": {"query": query, "max_results": max_results},
            "schedule": {"type": "cron", "value": cron, "timezone": timezone},
        }
        if include_domains:
            body["search"]["include_domains"] = include_domains
        if webhook_url:
            body["webhook"] = {"url": webhook_url,
                               "events": ["monitor.run.completed", "monitor.run.failed",
                                          "monitor.disabled"]}
        if metadata:
            body["metadata"] = metadata
        if name:
            body["name"] = name[:200]
        if output_schema:
            body["output_schema"] = output_schema
        hdrs = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self._request("POST", "/v1/monitors", body, headers=hdrs)

    def list_monitors(self, **filters) -> dict:
        return self._request("GET", "/v1/monitors", params=filters or None)

    def get_monitor(self, monitor_id: str) -> dict:
        return self._request("GET", f"/v1/monitors/{monitor_id}")

    def delete_monitor(self, monitor_id: str) -> dict:
        return self._request("DELETE", f"/v1/monitors/{monitor_id}")

    def trigger_monitor(self, monitor_id: str) -> dict:
        """Run now. Useful in a demo: the first run of a page monitor is the baseline."""
        return self._request("POST", f"/v1/monitors/{monitor_id}/trigger")

    def get_run(self, monitor_id: str, run_id: str) -> dict:
        return self._request("GET", f"/v1/monitors/{monitor_id}/runs/{run_id}")

    def monitor_versions(self, monitor_id: str, limit: int = 50, cursor: str | None = None) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        return self._request("GET", f"/v1/monitors/{monitor_id}/versions", params=params)
