"""Every price we store and show is in euros. Shops quote USD, GBP, SEK…: convert on the way in.

Rates: the ECB reference rates through frankfurter.dev, refreshed at most every 12 h; when that is unreachable,
the table below (the ECB rates of 3 December 2026). One rate for a whole history, so a "real drop vs fake sale"
verdict compares like with like.
"""
from __future__ import annotations

import time
from typing import Any

import httpx

# units of the currency per 1 EUR (fallback when the live rates can't be fetched)
_FALLBACK = {"EUR": 1.0, "USD": 1.0827, "GBP": 0.834, "SEK": 11.2225, "NOK": 10.677, "DKK": 7.4733,  # ECB, 3 Dec 2026
             "PLN": 4.4325, "CHF": 0.9187, "CZK": 24.331, "HUF": 369.48, "JPY": 173.61, "CAD": 1.5439,
             "AUD": 1.6363, "CNY": 7.2094}
_SYMBOLS = {"€": "EUR", "$": "USD", "US$": "USD", "£": "GBP", "¥": "JPY", "zł": "PLN", "Kč": "CZK", "Ft": "HUF",
            "CA$": "CAD", "A$": "AUD", "Fr.": "CHF"}
_rates: dict[str, float] = dict(_FALLBACK)
_fetched = 0.0


def _refresh() -> None:
    global _rates, _fetched
    if time.time() - _fetched < 12 * 3600:
        return
    _fetched = time.time()  # also on failure: don't retry on every price
    try:
        r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"base": "EUR"}, timeout=3, follow_redirects=True)
        r.raise_for_status()
        _rates = {**_FALLBACK, **r.json()["rates"], "EUR": 1.0}
    except Exception:
        pass


def code(cur: Any, shop: str = "") -> str:
    """'$', 'usd', 'kr' (by the shop's country) … → an ISO code; unknown → EUR."""
    c = str(cur or "EUR").strip()
    if c in _SYMBOLS:
        return _SYMBOLS[c]
    if c.lower() in ("kr", "kr.", ":-"):
        return {"no": "NOK", "dk": "DKK"}.get(shop.rsplit(".", 1)[-1], "SEK")
    return c.upper() if c.upper() in _rates or c.upper() in _FALLBACK else "EUR"


def to_eur_cents(cents: int | None, cur: Any, shop: str = "") -> int | None:
    if cents is None:
        return None
    c = code(cur, shop)
    if c == "EUR":
        return cents
    _refresh()
    return int(round(cents / _rates.get(c, _FALLBACK.get(c, 1.0))))


def convert_candidate(d: dict) -> dict:
    """An extracted page (price_cents, was_price_cents, lowest_30d_cents, currency) → the same in euros."""
    c = code(d.get("currency"), d.get("shop") or "")
    if c != "EUR":
        for k in ("price_cents", "was_price_cents", "lowest_30d_cents"):
            d[k] = to_eur_cents(d.get(k), c)
        d["original_currency"] = c
    d["currency"] = "EUR"
    return d


def migrate(conn) -> int:
    """One-off and idempotent: offers stored in another currency (and their price history) → euros."""
    rows = conn.execute("SELECT id, currency, shop FROM offers WHERE currency != 'EUR'").fetchall()
    for oid, cur, shop in rows:
        c = code(cur, shop)
        f = (lambda v: to_eur_cents(v, c)) if c != "EUR" else (lambda v: v)
        o = conn.execute("SELECT price_cents, was_price_cents, lowest_30d_cents FROM offers WHERE id=?", (oid,)).fetchone()
        conn.execute("UPDATE offers SET price_cents=?, was_price_cents=?, lowest_30d_cents=?, currency='EUR' WHERE id=?",
                     (*(f(v) for v in o), oid))
        for pid, p, w in conn.execute("SELECT id, price_cents, was_price_cents FROM price_points WHERE offer_id=?",
                                      (oid,)).fetchall():
            conn.execute("UPDATE price_points SET price_cents=?, was_price_cents=? WHERE id=?", (f(p), f(w), pid))
    return len(rows)
