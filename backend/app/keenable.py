"""Keenable REST client (spec §3, §8.3): search, fetch (+ prompt), Time Machine, page monitors.

With KEENABLE_API_KEY it uses the keyed endpoints; without one, search and fetch fall back to the
keyless public endpoints (shared per-IP quota); Time Machine and monitors need the key.
KEENABLE_FAKE=1 serves canned data so tests and an offline demo spend nothing.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from . import config

APP_TITLE = "arctic-express"


class KeenableError(Exception):
    def __init__(self, status: int, body: Any):
        self.status, self.body = status, body
        super().__init__(f"Keenable {status}: {str(body)[:300]}")


class Keenable:
    def __init__(self, api_key: str | None = None, timeout_s: float = 90):
        self.api_key = api_key if api_key is not None else config.KEENABLE_API_KEY
        headers = {"Content-Type": "application/json", "X-Keenable-Title": APP_TITLE}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        self.http = httpx.Client(base_url=config.KEENABLE_BASE, timeout=timeout_s, headers=headers)
        self.calls = 0

    def _post(self, path: str, body: dict, headers: dict | None = None, method: str = "POST") -> dict:
        self.calls += 1
        delay = 1.0
        for attempt in range(4):
            r = self.http.request(method, path, json=body if method != "GET" else None, headers=headers)
            if r.status_code < 400:
                return r.json() if r.content else {}
            try:
                err: Any = r.json()
            except ValueError:
                err = r.text
            if r.status_code in (400, 401, 402, 403, 404, 409, 422) or attempt == 3:
                raise KeenableError(r.status_code, err)
            time.sleep(float(r.headers.get("Retry-After", delay)) if r.status_code == 429 else delay)
            delay *= 2
        raise KeenableError(599, "unreachable")

    def _needs_key(self, what: str) -> None:
        if not self.api_key:
            raise KeenableError(401, f"{what} needs KEENABLE_API_KEY")

    # search / fetch ---------------------------------------------------------------
    def search(self, query: str, max_results: int = 10, mode: str | None = None) -> list[dict]:
        body: dict[str, Any] = {"query": query, "max_results": max_results}
        if mode:
            body["mode"] = mode
        path = "/v1/search" if self.api_key else "/v1/search/public"
        return self._post(path, body).get("results", [])

    def fetch(self, urls: list[str], prompt: str | None = None, max_age_hours: float | None = None,
              max_chars: int | None = None) -> list[dict]:
        body: dict[str, Any] = {"urls": urls[: 20 if self.api_key else 10]}
        content: dict[str, Any] = {}
        if prompt:
            content["prompt"] = prompt[:2000]
        if max_chars:
            content["max_chars"] = max_chars
        if content:
            body["content"] = content
        if max_age_hours is not None:
            body["retrieval"] = {"max_age_hours": max_age_hours}
        path = "/v1/fetch" if self.api_key else "/v1/fetch/public"
        return self._post(path, body).get("results", [])

    # Time Machine -----------------------------------------------------------------
    def tm_versions(self, url: str, limit: int = 50) -> list[dict]:
        self._needs_key("Time Machine")
        d = self._post("/v1/time-machine/versions", {"url": url, "limit": limit})
        return d.get("versions") or d.get("results") or []

    def tm_fetch(self, urls: list[str], as_of: str, prompt: str | None = None) -> list[dict]:
        self._needs_key("Time Machine")
        body: dict[str, Any] = {"urls": urls[:10], "as_of": as_of}
        if prompt:
            body["content"] = {"prompt": prompt[:2000]}
        return self._post("/v1/time-machine/fetch", body).get("results", [])

    def tm_search(self, query: str, as_of: str, max_results: int = 10) -> list[dict]:
        self._needs_key("Time Machine")
        return self._post("/v1/time-machine/search",
                          {"query": query, "as_of": as_of, "max_results": max_results}).get("results", [])

    # monitors ---------------------------------------------------------------------
    def monitor_create(self, url: str, watch_for: str, webhook_url: str | None, interval: str = "6h",
                       name: str | None = None, metadata: dict | None = None) -> dict:
        self._needs_key("Monitors")
        body: dict[str, Any] = {
            "type": "page",
            "page": {"url": url, "watch_for": watch_for, "sensitivity": "meaningful"},
            "schedule": {"type": "interval", "value": interval},
            "output_schema": {
                "type": "object",
                "properties": {
                    "price_eur": {"type": "number"}, "was_price_eur": {"type": "number"},
                    "lowest_30d_eur": {"type": "number"},
                    "sizes_in_stock": {"type": "array", "items": {"type": "string"}},
                },
            },
        }
        if webhook_url:
            body["webhook"] = {"url": webhook_url}
        if name:
            body["name"] = name[:200]
        if metadata:
            body["metadata"] = {k: str(v) for k, v in metadata.items()}
        return self._post("/v1/monitors", body, headers={"Idempotency-Key": f"ae-{url}"[:200]})

    def monitor_delete(self, monitor_id: str) -> dict:
        self._needs_key("Monitors")
        return self._post(f"/v1/monitors/{monitor_id}", {}, method="DELETE")

    def monitor_trigger(self, monitor_id: str) -> dict:
        self._needs_key("Monitors")
        return self._post(f"/v1/monitors/{monitor_id}/trigger", {})

    def monitor_versions(self, monitor_id: str) -> dict:
        self._needs_key("Monitors")
        return self._post(f"/v1/monitors/{monitor_id}/versions", {}, method="GET")


# ---------------------------------------------------------------------------- helpers
PRICE_PROMPT = (
    "This is a shop's product page. Answer ONLY with JSON, no prose: "
    '{"name": str, "brand": str|null, "model": str|null, "variant": str|null, '
    '"price": number|null, "currency": "EUR"|..., "was_price": number|null (the struck-through old price, if shown), '
    '"lowest_30d": number|null (the EU "lowest price in the last 30 days", if shown), '
    '"in_stock": bool|null, "sizes_in_stock": [str], "image_url": str|null}. '
    "Use null when the page does not show a value. Never guess a price."
)


def parse_json(text: str | None) -> dict | None:
    """Fetch-with-prompt returns the model's answer as text; pull the JSON object out of it."""
    if not text:
        return None
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else None
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else None
        except ValueError:
            return None
    return None


def to_cents(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        if isinstance(v, str):
            v = float(re.sub(r"[^\d.,]", "", v).replace(",", "."))
        return int(round(float(v) * 100))
    except (TypeError, ValueError):
        return None


def shop_of(url: str) -> str:
    m = re.match(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1) if m else url


# ------------------------------------------------------------------------------ fake
class FakeKeenable(Keenable):
    """Deterministic, offline. A small catalogue of winter jackets with a known fake sale."""

    CATALOG = [
        ("https://zio.fi/sorel-joan-frwd-cozy-black", "Sorel Joan FRWD Cozy", "Sorel", "Joan FRWD Cozy", "black", 149, 219, 149,
         {"warmth": "arctic", "length": "long", "style": "parka"}),
        ("https://www.zalando.fi/sorel-joan-frwd-cozy-black", "Sorel Joan FRWD Cozy", "Sorel", "Joan FRWD Cozy", "black", 169, None, None,
         {"warmth": "arctic", "length": "long", "style": "parka"}),
        ("https://www.partioaitta.fi/fjallraven-expedition-down", "Fjällräven Expedition Down Jacket", "Fjällräven", "Expedition Down", "navy", 329, None, None,
         {"warmth": "arctic", "length": "hip", "style": "puffer"}),
        ("https://www.stadium.fi/halti-rain-shell", "Halti Rain Shell", "Halti", "Rain Shell", "red", 79, None, None,
         {"warmth": "light", "length": "hip", "style": "shell"}),
        ("https://www.zalando.fi/only-wool-coat-grey", "ONLY Wool Coat", "ONLY", "Wool Coat", "grey", 89, 119, 95,
         {"warmth": "mid", "length": "knee", "style": "coat"}),
        ("https://www.xxl.fi/reima-kids-snow-jacket", "Reima Kids Snow Jacket", "Reima", "Kids Snow", "pink", 99, None, None,
         {"warmth": "arctic", "length": "hip", "style": "kids"}),
    ]

    def __init__(self) -> None:  # no network
        self.api_key = "fake"
        self.calls = 0

    def _item(self, url: str):
        return next((c for c in self.CATALOG if c[0] == url), None)

    def search(self, query: str, max_results: int = 10, mode: str | None = None) -> list[dict]:
        self.calls += 1
        q = query.lower()
        hits = [c for c in self.CATALOG if any(w in (c[1] + " " + c[2]).lower() for w in q.split())]
        hits += [c for c in self.CATALOG if c not in hits]  # a broad query still sees the whole catalogue
        return [{"title": c[1] + " " + c[4], "url": c[0], "snippet": f"Price: €{c[5]}"} for c in hits[:max_results]]

    def fetch(self, urls: list[str], prompt: str | None = None, max_age_hours: float | None = None,
              max_chars: int | None = None) -> list[dict]:
        self.calls += 1
        out = []
        for u in urls:
            c = self._item(u)
            if not c:
                out.append({"url": u, "error": "not_found"})
                continue
            out.append({"url": u, "title": c[1], "content": json.dumps({
                "name": c[1], "brand": c[2], "model": c[3], "variant": c[4], "price": c[5], "currency": "EUR",
                "was_price": c[6], "lowest_30d": c[7], "in_stock": True, "sizes_in_stock": ["S", "M", "L"],
                "image_url": f"https://img.example/{c[3].replace(' ', '-')}.jpg", "attributes": c[8]})})
        return out

    def tm_versions(self, url: str, limit: int = 50) -> list[dict]:
        self.calls += 1
        return [{"acquired_at": d} for d in ("2026-11-15T00:00:00Z", "2026-08-01T00:00:00Z", "2026-05-31T00:00:00Z")]

    def tm_fetch(self, urls: list[str], as_of: str, prompt: str | None = None) -> list[dict]:
        return self.fetch(urls, prompt)  # same price at every capture: the zio.fi "sale" never ended

    def tm_search(self, query: str, as_of: str, max_results: int = 10) -> list[dict]:
        return self.search(query, max_results)

    def monitor_create(self, url, watch_for, webhook_url, interval="6h", name=None, metadata=None) -> dict:
        self.calls += 1
        return {"id": "mon_" + str(abs(hash(url)) % 10**8)}

    def monitor_delete(self, monitor_id: str) -> dict:
        return {"deleted": True}

    def monitor_trigger(self, monitor_id: str) -> dict:
        return {"triggered": True}

    def monitor_versions(self, monitor_id: str) -> dict:
        return {"versions": []}


_client: Keenable | None = None


def client() -> Keenable:
    global _client
    if _client is None:
        _client = FakeKeenable() if config.KEENABLE_FAKE else Keenable()
    return _client


def set_client(k: Keenable) -> None:
    global _client
    _client = k
