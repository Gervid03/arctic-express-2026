"""E-commerce market intelligence built on Keenable.

- find_offers     : live offers for a product across stores (search + structured fetch)
- get_offer       : structured product data from one product page
- price_history   : past prices from Time Machine snapshots
- check_deal      : is the current 'sale' real?
"""
from __future__ import annotations

import re
import statistics
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from keenable_client import Keenable, KeenableError

# JSON Schema passed to /v1/fetch -> each page returns a `structured` object
OFFER_SCHEMA = {
    "type": "object",
    "properties": {
        "is_product_page": {"type": "boolean",
                            "description": "True only if the page sells one specific product"},
        "product_name": {"type": "string"},
        "brand": {"type": "string"},
        "price": {"type": "number", "description": "Current selling price, numbers only"},
        "original_price": {"type": "number",
                           "description": "Struck-through / 'was' / compare-at price if shown, else omit"},
        "currency": {"type": "string", "description": "ISO code like EUR, USD"},
        "in_stock": {"type": "boolean"},
        "sizes_available": {"type": "array", "items": {"type": "string"}},
        "rating": {"type": "number"},
        "review_count": {"type": "integer"},
        "shipping_info": {"type": "string"},
        "features": {"type": "array", "items": {"type": "string"},
                     "description": "Short product qualities: materials, waterproof, warm, recycled, etc."},
    },
    "required": ["is_product_page"],
}

# Shop domains we don't want in results (reviews, forums, video)
NON_SHOP_DOMAINS = {"reddit.com", "youtube.com", "wikipedia.org", "quora.com", "pinterest.com",
                    "facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com"}


def _domain(url: str) -> str:
    d = urlparse(url).netloc.lower()
    return d[4:] if d.startswith("www.") else d


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------- live offers
def get_offers_for_urls(k: Keenable, urls: list[str], live: bool = False) -> list[dict]:
    res = k.fetch(urls, schema=OFFER_SCHEMA, max_chars=4000,
                  max_age_hours=0 if live else 48)
    out = []
    for r in res.get("results", []):
        if "error" in r:
            out.append({"url": r.get("url"), "error": r["error"].get("code")})
            continue
        s = r.get("structured") or {}
        if not s.get("is_product_page") or s.get("price") is None:
            continue
        s.pop("is_product_page", None)
        out.append({"store": _domain(r["url"]), "url": r["url"], "title": r.get("title"), **s,
                    "image": r.get("image")})
    return out


def find_offers(k: Keenable, product: str, max_results: int = 8,
                max_price: float | None = None, size: str | None = None,
                country_hint: str | None = None, one_per_store: bool = True) -> list[dict]:
    q = f"{product} buy online price"
    if country_hint:
        q += f" {country_hint}"
    hits = k.search(q, max_results=min(max_results * 2, 20)).get("results", [])
    urls, seen = [], set()
    for h in hits:
        d = _domain(h["url"])
        key = d if one_per_store else h["url"]
        if any(d.endswith(x) for x in NON_SHOP_DOMAINS) or key in seen:
            continue
        seen.add(key)  # one offer per store (same product) or per page (projects)
        urls.append(h["url"])
    if not urls:
        return []
    offers = [o for o in get_offers_for_urls(k, urls[:max_results]) if "error" not in o]
    if max_price is not None:
        offers = [o for o in offers if o["price"] <= max_price]
    if size:
        def has_size(o):
            sizes = [str(s).lower() for s in (o.get("sizes_available") or [])]
            return not sizes or size.lower() in sizes  # unknown sizes -> keep
        offers = [o for o in offers if has_size(o)]
    return sorted(offers, key=lambda o: (not o.get("in_stock", True), o["price"]))


# ---------------------------------------------------------------------- history
_PRICE_RE = re.compile(
    r"(?P<pre>[€$£])\s?(?P<a>\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?)"
    r"|(?P<b>\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?)\s?(?P<post>€|EUR|USD|GBP|kr|SEK)",
    re.I,
)


def _to_number(s: str) -> float | None:
    s = s.replace(" ", "")
    if "," in s and "." in s:  # 1.299,00 or 1,299.00
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:  # 49,90 (decimal) vs 1,299 (thousands)
        s = s.replace(",", ".") if len(s.split(",")[-1]) <= 2 else s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if 0.5 <= v <= 100_000 else None


def extract_prices(text: str, near: float | None = None) -> list[float]:
    vals = []
    for m in _PRICE_RE.finditer(text):
        v = _to_number(m.group("a") or m.group("b"))
        if v is not None:
            vals.append(v)
    if near:  # keep values in a plausible band around the current price
        vals = [v for v in vals if near * 0.3 <= v <= near * 3]
    return vals


def _likely_price(vals: list[float]) -> float | None:
    """Most frequent price on the page; ties go to the first one seen (usually the main price)."""
    if not vals:
        return None
    counts = Counter(vals)
    top = max(counts.values())
    return next(v for v in vals if counts[v] == top)


def price_history(k: Keenable, url: str, days: int = 180, points: int = 8,
                  reference_price: float | None = None) -> dict:
    # round to the day so repeated calls hit the cache
    now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    vers = k.tm_versions(url, frm=_iso(now - timedelta(days=days)), to=_iso(now),
                         collapse="week", limit=100).get("versions", [])
    if not vers:
        return {"url": url, "points": [], "note": "No archived copies found for this page."}
    # spread the sample evenly over the window (versions come newest first)
    step = max(1, len(vers) // points)
    sample = vers[::step][:points]
    history = []
    for v in sample:
        r = k.tm_fetch([url], as_of=v["acquired_at"], max_chars=30_000)["results"][0]
        if r.get("status") != "ok":
            continue
        vals = extract_prices(r.get("content", ""), near=reference_price)
        p = _likely_price(vals)
        if p is not None:
            history.append({"date": r.get("acquired_at", v["acquired_at"])[:10], "price": p,
                            "candidates": sorted(set(vals))[:6]})
    history.sort(key=lambda x: x["date"])
    prices = [h["price"] for h in history]
    stats = {}
    if prices:
        stats = {"min": min(prices), "max": max(prices),
                 "median": statistics.median(prices), "samples": len(prices)}
    return {"url": url, "window_days": days, "points": history, "stats": stats,
            "note": "Prices are parsed from archived page text; verify against the snapshot."}


# ---------------------------------------------------------------------- deal check
_TM_OFF_UNTIL = 0.0  # Time Machine answered 403: skip it (and the live read) for a while
TM_OFF_REASON = "Time Machine is not enabled for this Keenable organization."


def _is_target_blocked(e: KeenableError) -> bool:
    return isinstance(e.body, dict) and e.body.get("code") == "target_blocked"


def check_deal(k: Keenable, url: str, days: int = 180) -> dict:
    global _TM_OFF_UNTIL
    tm_off = time.time() < _TM_OFF_UNTIL
    try:
        # without history the verdict is "unknown" anyway, so a cached read is enough
        current = get_offers_for_urls(k, [url], live=not tm_off)
    except KeenableError as e:
        if _is_target_blocked(e):
            return {"url": url, "verdict": "unknown",
                    "reason": "This store blocks automated page reading, so the price can't be checked."}
        raise
    if not current or "error" in current[0]:
        return {"url": url, "verdict": "unknown", "reason": "Could not read the current price."}
    cur = current[0]
    if tm_off:
        return {"url": url, "current": cur, "verdict": "unknown", "reason": TM_OFF_REASON}
    price, was = cur["price"], cur.get("original_price")
    try:
        hist = price_history(k, url, days=days, reference_price=price)
    except KeenableError as e:
        if e.status == 403 and not _is_target_blocked(e):
            _TM_OFF_UNTIL = time.time() + 600  # short: Keenable may switch it on any time
            return {"url": url, "current": cur, "verdict": "unknown", "reason": TM_OFF_REASON}
        raise
    s = hist.get("stats") or {}
    if not s:
        return {"url": url, "current": cur, "verdict": "unknown",
                "reason": "No usable price history.", "history": hist}

    reasons = []
    if was and was > s["max"] * 1.05:
        reasons.append(f"The 'was' price €{was:g} was never charged in the last {days} days "
                       f"(highest seen €{s['max']:g}).")
    if price <= s["min"] * 1.02 and price < s["median"] * 0.92:
        verdict = "real_deal"
        reasons.append(f"€{price:g} is the lowest price in {days} days "
                       f"(usual €{s['median']:g}).")
    elif price >= s["median"] * 0.97:
        verdict = "fake_discount" if was else "normal_price"
        reasons.append(f"€{price:g} is about the usual price (€{s['median']:g}).")
    else:
        verdict = "decent_deal"
        reasons.append(f"€{price:g} is below the usual €{s['median']:g} but above the low of "
                       f"€{s['min']:g}.")
    savings = round((s["median"] - price) / s["median"] * 100, 1) if s["median"] else None
    return {"url": url, "current": cur, "verdict": verdict, "real_savings_vs_median_pct": savings,
            "reasons": reasons, "history": hist}
