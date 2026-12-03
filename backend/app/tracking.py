"""New price points from monitors and rechecks → the deal rule → maybe an event turn (spec §6.5)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from . import config, deals, research, services
from .db import all_, dumps, ex, now, one
from .keenable import to_cents


def observe(offer_id: int, point: dict, source: str, payload: Any = None) -> dict:
    """Store a new observation and decide whether it matters. Significant → an event turn in the background."""
    project_id = services.offer_project(offer_id)
    earlier = services.history(offer_id)
    services.add_point(offer_id, point, source=source)
    max_price = services.constraint_value(project_id, "max_price")
    size = services.constraint_value(project_id, "size")
    sig, kind, reason = deals.significance(point, earlier, int(max_price) if isinstance(max_price, (int, float)) else None,
                                           str(size) if size else None)
    eid = ex("""INSERT INTO events(source, offer_id, payload_json, significant, reason, received_at, processed_at)
                VALUES (?,?,?,?,?,?,?)""", source, offer_id, dumps(payload or point), int(sig), reason, now(), now())
    if sig:
        from .agent import run_event_turn_async
        o = services.offer(offer_id)
        run_event_turn_async(project_id, {"event_id": eid, "kind": kind, "reason": reason, "offer_id": offer_id,
                                          "shop": o["shop"], "url": o["url"], "new": point,
                                          "history": [{k: p[k] for k in ("capture_at", "observed_at", "price_cents", "was_price_cents")}
                                                      for p in earlier[-8:]]})
    return {"event_id": eid, "significant": sig, "kind": kind, "reason": reason}


# --------------------------------------------------------------------- Keenable webhook
def verify_signature(headers: dict[str, str], body: bytes) -> bool:
    """Standard Webhooks: v1,<base64 HMAC-SHA256 of "{id}.{timestamp}.{body}"> with the whsec_ secret."""
    secret = config.KEENABLE_WEBHOOK_SECRET
    if not secret:
        return True  # not configured (local dev)
    wid, ts, sigs = headers.get("webhook-id"), headers.get("webhook-timestamp"), headers.get("webhook-signature", "")
    if not wid or not ts or abs(time.time() - int(ts)) > 600:
        return False
    key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    mac = base64.b64encode(hmac.new(key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(mac, s.split(",", 1)[-1]) for s in sigs.split())


def _find(obj: Any, *keys: str) -> Any:
    """First value under any of the keys, anywhere in a nested payload."""
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k] not in (None, ""):
                return obj[k]
        for v in obj.values():
            r = _find(v, *keys)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, *keys)
            if r is not None:
                return r
    return None


def handle_webhook(payload: dict) -> dict:
    offer_id = _find(payload, "offer_id")
    mid = _find(payload, "monitor_id") or (payload.get("data") or {}).get("monitor", {}).get("id")
    o = None
    if offer_id:
        o = one("SELECT id FROM offers WHERE id=?", int(offer_id))
    if not o and mid:
        o = one("SELECT id FROM offers WHERE monitor_id=?", str(mid))
    if not o:
        ex("INSERT INTO events(source, payload_json, reason, received_at) VALUES ('keenable_webhook', ?, 'unknown offer', ?)",
           dumps(payload), now())
        return {"ok": True, "matched": False}
    price = to_cents(_find(payload, "price_eur", "price"))
    point = {"price_cents": price, "was_price_cents": to_cents(_find(payload, "was_price_eur", "was_price")),
             "lowest_30d_cents": to_cents(_find(payload, "lowest_30d_eur", "lowest_30d")),
             "sizes": _find(payload, "sizes_in_stock") or [], "in_stock": _find(payload, "in_stock")}
    if price is None:  # the monitor saw a change but gave no number: read the page now
        r = research.inspect_offer(o["id"])
        point.update({k: r.get(k) for k in ("price_cents", "was_price_cents", "lowest_30d_cents", "in_stock", "sizes")})
        services_history_pop(o["id"])  # inspect_offer stored a point already; observe() stores its own
    return {"ok": True, "matched": True, **observe(o["id"], point, "monitor", payload)}


def services_history_pop(offer_id: int) -> None:
    last = one("SELECT id FROM price_points WHERE offer_id=? ORDER BY id DESC LIMIT 1", offer_id)
    if last:
        ex("DELETE FROM price_points WHERE id=?", last["id"])


# ------------------------------------------------------------------------ scheduled jobs
def recheck_project(project_id: int) -> list[dict]:
    from .keenable import PRICE_PROMPT, client
    out = []
    offers = research.offers_to_recheck(project_id)
    for i in range(0, len(offers), 10):
        batch = offers[i:i + 10]
        pages = {p["url"]: p for p in client().fetch([o["url"] for o in batch], prompt=PRICE_PROMPT, max_age_hours=0)}
        for o in batch:
            c = research._extract(pages.get(o["url"], {"error": "missing"}))
            if not c or not c["price_cents"]:
                continue
            out.append({"offer_id": o["id"], **observe(o["id"], c, "fetch")})
    return out


def run_job(job: dict) -> Any:
    if job["kind"] == "recheck_offers":
        return recheck_project(job["project_id"])
    if job["kind"] == "find_offers":
        pid = (job.get("payload") or {}).get("product_id")
        if pid:
            return [services.add_offer(pid, c) for c in research.find_offers(pid)]
    return None


def due_jobs() -> list[dict]:
    return all_("SELECT * FROM jobs WHERE enabled=1 AND next_run_at<=? ORDER BY next_run_at", now())


def mark_ran(job: dict) -> None:
    from datetime import datetime, timedelta, timezone
    nxt = (datetime.now(timezone.utc) + timedelta(minutes=job["every_minutes"])).isoformat(timespec="seconds")
    ex("UPDATE jobs SET last_run_at=?, next_run_at=? WHERE id=?", now(), nxt, job["id"])


def payload_json(v: Any) -> str:
    return json.dumps(v, default=str)
