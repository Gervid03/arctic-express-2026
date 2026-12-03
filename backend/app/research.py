"""Keenable-backed research operations (spec §8.1): plain code the agent's tools and the scheduler call."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
from typing import Any

from . import config, deals, fx, services
from .db import all_, ex, one
from .keenable import PRICE_PROMPT, KeenableError, client, parse_json, shop_of, to_cents

NON_PRODUCT_HINTS = ("/search", "/blog", "reddit.com", "youtube.com", "wikipedia.org", "/category", "/c/", "?q=")


def _extract(page: dict) -> dict | None:
    """One fetched page → a normalised candidate dict, or None when the page has no usable product."""
    if page.get("error"):
        return None
    d = parse_json(page.get("content"))
    if not d or not (d.get("name") or page.get("title")):
        return None
    return fx.convert_candidate({  # every stored price is in euros
        "url": page["url"], "shop": shop_of(page["url"]),
        "name": d.get("name") or page.get("title"), "brand": d.get("brand"), "model": d.get("model"),
        "variant": d.get("variant"), "image_url": d.get("image_url") or page.get("image"),
        "price_cents": to_cents(d.get("price")), "currency": d.get("currency") or "EUR",
        "was_price_cents": to_cents(d.get("was_price")), "lowest_30d_cents": to_cents(d.get("lowest_30d")),
        "in_stock": d.get("in_stock"), "sizes": d.get("sizes_in_stock") or [],
        "attributes": d.get("attributes") or {},
    })


_PRICE = re.compile(r"(?:(€|\$|£|EUR|USD|GBP)\s?(\d[\d\s.,]*\d|\d))|(?:(\d[\d\s.,]*\d|\d)\s?(€|EUR|kr|zł))")


def scan(query: str, n: int = 10) -> list[dict]:
    """Search only (no page reads): what kinds of products exist, with the price if the snippet shows one."""
    out = []
    for r in client().search(query, max_results=n):
        snip = (r.get("snippet") or r.get("description") or "")
        m = _PRICE.search(snip) or _PRICE.search(r.get("title") or "")
        price = None
        if m:
            cur = m.group(1) or m.group(4)
            num = (m.group(2) or m.group(3)).replace(" ", "")
            price = f"{cur} {num}" if cur else num
            c = fx.code(cur, shop_of(r.get("url") or "")) if cur else "EUR"
            cents = to_cents(num.replace(",", "") if re.search(r",\d{3}(?!\d)", num) else num)
            if cents is not None:
                eur = fx.to_eur_cents(cents, c) / 100
                price = f"€{eur:,.2f}" + ("" if c == "EUR" else f" (≈, from {cur} {num})")
        out.append({"title": r.get("title"), "url": r.get("url"), "shop": shop_of(r.get("url") or ""),
                    "price": price, "snippet": snip[:240]})
    return out


def find_candidates(query: str, n: int = 8) -> list[dict]:
    """Search, then read the product pages with an extraction prompt. Returns unsaved candidates."""
    k = client()
    results = k.search(query, max_results=min(25, n * 3))
    urls = [r["url"] for r in results if not any(h in r["url"] for h in NON_PRODUCT_HINTS)]
    seen_shops: dict[str, int] = {}
    picked = []
    for u in urls:  # at most 3 per shop, for spread
        s = shop_of(u)
        if seen_shops.get(s, 0) < 3:
            picked.append(u)
            seen_shops[s] = seen_shops.get(s, 0) + 1
    out: list[dict] = []
    for i in range(0, min(len(picked), n * 2), 10):
        for page in k.fetch(picked[i:i + 10], prompt=PRICE_PROMPT):
            c = _extract(page)
            if c:
                out.append(c)
        if len(out) >= n:
            break
    return out[:n]


def inspect_offer(offer_id: int) -> dict:
    """Live read of one offer's page; stores a price point."""
    o = services.offer(offer_id)
    pages = client().fetch([o["url"]], prompt=PRICE_PROMPT, max_age_hours=0)
    c = _extract(pages[0]) if pages else None
    if not c:
        ex("UPDATE offers SET status='unavailable', last_checked_at=datetime('now') WHERE id=?", offer_id)
        return {"offer_id": offer_id, "status": "unavailable", "error": (pages[0].get("error") if pages else "no result")}
    services.add_point(offer_id, c, source="fetch")
    return {"offer_id": offer_id, **{k: c[k] for k in ("price_cents", "was_price_cents", "lowest_30d_cents",
                                                        "in_stock", "sizes")}}


def find_offers(product_id: int, max_new: int = 4) -> list[dict]:
    """The same model at other shops: search brand + model + variant, read each page, keep the matches."""
    p = services.product_detail(product_id)
    have = {o["url"] for o in p["offers"]}
    q = " ".join(x for x in (p.get("brand"), p.get("model") or p["name"], p.get("variant")) if x) + " price"
    found = []
    for c in find_candidates(q, n=max_new + len(have)):
        if c["url"] in have:
            continue
        same = (p.get("model") or p["name"]).lower().split()[0] in (c["name"] or "").lower()
        if same:
            found.append(c)
    return found[:max_new]


def price_history(offer_id: int, max_captures: int = 5) -> dict:
    """Time Machine: when Keenable captured the page, and the price at each capture. Stores the points and
    returns the history with a verdict (real_drop | fake_sale | flat | too_little_data)."""
    o = services.offer(offer_id)
    k = client()
    stored = {p["capture_at"] for p in services.history(offer_id) if p["source"] == "time_machine"}
    try:
        versions = k.tm_versions(o["url"])
    except KeenableError as e:
        versions, err = [], str(e)
    else:
        err = None
    dates = []
    for v in versions:
        at = v.get("acquired_at") or v.get("captured_at") or v.get("timestamp")
        if at and at not in stored:
            dates.append(at)
    # spread the captures over the window: newest, oldest, and some between
    if len(dates) > max_captures:
        step = (len(dates) - 1) / (max_captures - 1)
        dates = [dates[round(i * step)] for i in range(max_captures)]
    def read(at: str):
        try:
            pages = k.tm_fetch([o["url"]], as_of=_after(at), prompt=PRICE_PROMPT)
        except KeenableError as e:
            return at, None, str(e)
        page = pages[0] if pages else {}
        return at, (None if page.get("status") == "not_captured" else _extract(page)), None

    with ThreadPoolExecutor(max_workers=5) as pool:  # captures in parallel (Keenable allows 10 req/s)
        for at, c, e in pool.map(read, dates):
            err = e or err
            if c and c["price_cents"]:
                services.add_point(offer_id, c, source="time_machine", capture_at=at)
    hist = services.history(offer_id)
    current = services.offer(offer_id)
    earlier = [p for p in hist if p["source"] == "time_machine"] or hist[:-1]
    v = deals.verdict(current, earlier)
    return {"offer_id": offer_id, "url": o["url"], "points": hist, **v, **({"error": err} if err else {})}


def _after(at: str) -> str:
    """An as_of just after a capture time, RFC 3339 with a zone (a bare date is a 400)."""
    try:
        t = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return at
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (t + timedelta(minutes=1)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def watch(offer_id: int) -> dict:
    project_id = services.offer_project(offer_id)
    o = services.offer(offer_id)
    if o["monitor_id"]:
        return {"offer_id": offer_id, "monitor_id": o["monitor_id"], "already": True}
    n = one("""SELECT COUNT(*) AS n FROM offers o JOIN products p ON p.id=o.product_id
               WHERE p.project_id=? AND o.monitor_id IS NOT NULL""", project_id)
    if n and n["n"] >= config.MAX_WATCHED_PER_PROJECT:
        return {"error": f"this project already watches {n['n']} offers (max {config.MAX_WATCHED_PER_PROJECT}); unwatch one first"}
    hook = f"{config.PUBLIC_URL.rstrip('/')}/webhooks/keenable" if config.PUBLIC_URL else None
    m = client().monitor_create(o["url"], watch_for="the price, the old/was price, the 30-day lowest price, and which sizes are in stock",
                                webhook_url=hook, name=f"ae offer {offer_id}", metadata={"offer_id": offer_id})
    mid = m.get("id") or m.get("monitor_id")
    ex("UPDATE offers SET monitor_id=?, status='watched' WHERE id=?", mid, offer_id)
    return {"offer_id": offer_id, "monitor_id": mid, "webhook": bool(hook)}


def unwatch(offer_id: int) -> dict:
    o = services.offer(offer_id)
    if o["monitor_id"]:
        try:
            client().monitor_delete(o["monitor_id"])
        except KeenableError:
            pass
    ex("UPDATE offers SET monitor_id=NULL, status='active' WHERE id=?", offer_id)
    return {"offer_id": offer_id, "unwatched": True}


def offers_to_recheck(project_id: int) -> list[dict[str, Any]]:
    return all_("""SELECT o.* FROM offers o JOIN products p ON p.id=o.product_id
                   WHERE p.project_id=? AND p.status IN ('candidate','shortlisted') AND o.status='active'
                   AND o.monitor_id IS NULL""", project_id)
