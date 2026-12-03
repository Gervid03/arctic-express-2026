"""Data operations shared by the REST API, the MCP server, the agent's tools and the scheduler."""
from __future__ import annotations

import hashlib
import secrets
from typing import Any

from . import deals
from .db import all_, dumps, ex, now, one, tx


class NotFound(Exception):
    pass


# --------------------------------------------------------------------------- users (§4)
def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_user(name: str, key: str | None = None) -> tuple[int, str]:
    key = key or "ae_" + secrets.token_urlsafe(24)
    uid = ex("INSERT INTO users(name, api_key_hash, created_at) VALUES (?,?,?)", name, _hash(key), now())
    return uid, key


def user_by_key(key: str | None) -> dict | None:
    if not key:
        return None
    return one("SELECT id, name FROM users WHERE api_key_hash=?", _hash(key))


# ------------------------------------------------------------------------- projects
def create_project(user_id: int, title: str) -> int:
    t = now()
    return ex("INSERT INTO projects(user_id, title, created_at, updated_at) VALUES (?,?,?,?)",
              user_id, title[:120], t, t)


def project_for(user_id: int, project_id: int) -> dict:
    p = one("SELECT * FROM projects WHERE id=? AND user_id=?", project_id, user_id)
    if not p:
        raise NotFound(f"project #{project_id}")
    return p


def list_projects(user_id: int) -> list[dict]:
    return all_(
        """SELECT p.id, p.title, p.status, p.brief, p.updated_at,
             (SELECT COUNT(*) FROM products WHERE project_id=p.id AND status IN ('candidate','shortlisted')) AS candidate_count,
             (SELECT COUNT(*) FROM feed WHERE project_id=p.id AND seen_ui_at IS NULL) AS unread_feed
           FROM projects p WHERE p.user_id=? ORDER BY p.updated_at DESC""", user_id)


def now_day() -> str:
    return now()[:10]


def project_owner(project_id: int) -> int:
    p = one("SELECT user_id FROM projects WHERE id=?", project_id)
    if not p:
        raise NotFound(f"project #{project_id}")
    return p["user_id"]


def touch(project_id: int) -> None:
    ex("UPDATE projects SET updated_at=? WHERE id=?", now(), project_id)


def project_detail(project_id: int) -> dict:
    p = one("SELECT * FROM projects WHERE id=?", project_id)
    if not p:
        raise NotFound(f"project #{project_id}")
    p["constraints"] = all_("SELECT id, kind, value_json, source_message_id FROM constraints WHERE project_id=? AND active=1",
                            project_id)
    p["hypotheses"] = all_("SELECT id, statement, confidence, status, evidence_json, asked_at FROM hypotheses "
                           "WHERE project_id=? ORDER BY status='open' DESC, confidence DESC", project_id)
    p["axes"] = all_("SELECT id, name, values_json, state, note FROM axes WHERE project_id=?", project_id)
    return p


def constraint_value(project_id: int, kind: str) -> Any:
    c = one("SELECT value_json FROM constraints WHERE project_id=? AND kind=? AND active=1 ORDER BY id DESC LIMIT 1",
            project_id, kind)
    return c["value"] if c else None


# ------------------------------------------------------------------------- messages
def add_message(project_id: int, role: str, channel: str, content: str, turn_id: int | None = None,
                meta: dict | None = None) -> int:
    return ex("INSERT INTO messages(project_id, role, channel, content, turn_id, meta_json, created_at) VALUES (?,?,?,?,?,?,?)",
              project_id, role, channel, content, turn_id, dumps(meta or {}), now())


def messages(project_id: int, limit: int = 200) -> list[dict]:
    rows = all_("SELECT * FROM messages WHERE project_id=? ORDER BY id DESC LIMIT ?", project_id, limit)
    return rows[::-1]


# ------------------------------------------------------------------ products & offers
def add_product(project_id: int, item: dict, round_: int, turn_id: int | None) -> int:
    t = now()
    pid = ex("""INSERT INTO products(project_id, name, brand, model, variant, image_url, attributes_json,
                status, status_reason, round, added_by_turn, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,'candidate',?,?,?,?,?)""",
             project_id, item.get("name") or "?", item.get("brand"), item.get("model"), item.get("variant"),
             item.get("image_url"), dumps(item.get("attributes") or {}), item.get("reason"), round_, turn_id, t, t)
    for o in item.get("offers") or ([item] if item.get("url") else []):
        add_offer(pid, o)
    return pid


def add_offer(product_id: int, o: dict) -> int:
    from .keenable import shop_of
    existing = one("SELECT id FROM offers WHERE product_id=? AND url=?", product_id, o["url"])
    if existing:
        oid = existing["id"]
    else:
        oid = ex("""INSERT INTO offers(product_id, shop, url, title, currency, created_at) VALUES (?,?,?,?,?,?)""",
                 product_id, o.get("shop") or shop_of(o["url"]), o["url"], o.get("title") or o.get("name"),
                 o.get("currency") or "EUR", now())
    if o.get("price_cents"):
        add_point(oid, o, source=o.get("source") or "fetch")
    return oid


def add_point(offer_id: int, pt: dict, source: str, capture_at: str | None = None) -> int:
    """Store a price observation; a live one (not a Time Machine capture) also updates the offer."""
    t = now()
    pid = ex("""INSERT INTO price_points(offer_id, observed_at, price_cents, was_price_cents, in_stock, sizes_json,
                source, capture_at) VALUES (?,?,?,?,?,?,?,?)""",
             offer_id, t, pt.get("price_cents"), pt.get("was_price_cents"),
             None if pt.get("in_stock") is None else int(bool(pt["in_stock"])), dumps(pt.get("sizes") or []),
             source, capture_at)
    if source != "time_machine":
        with tx() as c:
            c.execute("""UPDATE offers SET price_cents=COALESCE(?, price_cents), was_price_cents=?,
                         lowest_30d_cents=?, in_stock=COALESCE(?, in_stock), sizes_json=?, last_checked_at=?
                         WHERE id=?""",
                      (pt.get("price_cents"), pt.get("was_price_cents"), pt.get("lowest_30d_cents"),
                       None if pt.get("in_stock") is None else int(bool(pt["in_stock"])),
                       dumps(pt.get("sizes") or []), t, offer_id))
    return pid


def history(offer_id: int) -> list[dict]:
    return all_("""SELECT id, observed_at, capture_at, price_cents, was_price_cents, in_stock, sizes_json, source
                   FROM price_points WHERE offer_id=? ORDER BY COALESCE(capture_at, observed_at)""", offer_id)


def offer(offer_id: int) -> dict:
    o = one("SELECT * FROM offers WHERE id=?", offer_id)
    if not o:
        raise NotFound(f"offer #{offer_id}")
    return o


def offer_project(offer_id: int) -> int:
    r = one("SELECT p.project_id FROM offers o JOIN products p ON p.id=o.product_id WHERE o.id=?", offer_id)
    if not r:
        raise NotFound(f"offer #{offer_id}")
    return r["project_id"]


def _offer_summary(o: dict) -> dict:
    h = history(o["id"])
    fake, why = deals.is_fake_sale(o, h)
    return {"offer_id": o["id"], "shop": o["shop"], "url": o["url"], "price_cents": o["price_cents"],
            "currency": o["currency"], "was_price_cents": o["was_price_cents"], "status": o["status"],
            "in_stock": o["in_stock"], "trend": deals.trend(h), "fake_sale": fake, "fake_sale_reason": why or None,
            "points": len(h)}


def candidates(project_id: int, status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM products WHERE project_id=?"
    args: list[Any] = [project_id]
    if status:
        sql += " AND status=?"
        args.append(status)
    out = []
    for p in all_(sql + " ORDER BY status='shortlisted' DESC, status='eliminated', id", *args):
        offers = [_offer_summary(o) for o in all_("SELECT * FROM offers WHERE product_id=? AND status!='dropped'", p["id"])]
        priced = [o for o in offers if o["price_cents"]]
        best = min(priced, key=lambda o: o["price_cents"]) if priced else (offers[0] if offers else None)
        notes = one("SELECT COUNT(*) AS n FROM notes WHERE product_id=?", p["id"])
        out.append({"product_id": p["id"], "name": p["name"], "brand": p["brand"], "model": p["model"],
                    "variant": p["variant"], "image_url": p["image_url"], "attributes": p["attributes"],
                    "status": p["status"], "reason": p["status_reason"], "round": p["round"],
                    "best_offer": best, "offer_count": len(offers), "note_count": notes["n"] if notes else 0})
    return out


def product_detail(product_id: int) -> dict:
    p = one("SELECT * FROM products WHERE id=?", product_id)
    if not p:
        raise NotFound(f"product #{product_id}")
    p["offers"] = []
    for o in all_("SELECT * FROM offers WHERE product_id=?", product_id):
        s = _offer_summary(o)
        s["history"] = history(o["id"])
        s["monitor_id"] = o["monitor_id"]
        p["offers"].append(s)
    p["notes"] = all_("SELECT id, author, text, snapshot_json, created_at FROM notes WHERE product_id=? ORDER BY id",
                      product_id)
    return p


def product_project(product_id: int) -> int:
    r = one("SELECT project_id FROM products WHERE id=?", product_id)
    if not r:
        raise NotFound(f"product #{product_id}")
    return r["project_id"]


def set_status(project_id: int, product_ids: list[int], status: str, reason: str) -> list[int]:
    done = []
    with tx() as c:
        for pid in product_ids:
            cur = c.execute("UPDATE products SET status=?, status_reason=?, updated_at=? WHERE id=? AND project_id=?",
                            (status, reason, now(), pid, project_id))
            if cur.rowcount:
                done.append(pid)
    return done


# ---------------------------------------------------------------------------- notes
def add_note(project_id: int, product_id: int | None, author: str, text: str) -> dict:
    snap: dict[str, Any] = {}
    if product_id:
        if product_project(product_id) != project_id:
            raise NotFound(f"product #{product_id} in project #{project_id}")
        c = [x for x in candidates(project_id) if x["product_id"] == product_id][0]
        snap = {"name": c["name"], "variant": c["variant"], "attributes": c["attributes"], "best_offer": c["best_offer"]}
    nid = ex("""INSERT INTO notes(project_id, product_id, author, text, snapshot_json, seen_by_turn, created_at)
                VALUES (?,?,?,?,?,?,?)""", project_id, product_id, author, text, dumps(snap),
             0 if author == "agent" else None, now())
    return one("SELECT * FROM notes WHERE id=?", nid)  # type: ignore[return-value]


def notes(project_id: int) -> list[dict]:
    return all_("SELECT * FROM notes WHERE project_id=? ORDER BY id", project_id)


def unseen_notes(project_id: int) -> list[dict]:
    return all_("SELECT * FROM notes WHERE project_id=? AND author='user' AND seen_by_turn IS NULL ORDER BY id",
                project_id)


# ----------------------------------------------------------------------------- feed
def add_feed(project_id: int, kind: str, text: str, offer_id: int | None = None) -> int:
    return ex("INSERT INTO feed(project_id, kind, offer_id, text, created_at) VALUES (?,?,?,?,?)",
              project_id, kind, offer_id, text, now())


def feed(project_id: int, since: int | None, channel: str) -> list[dict]:
    rows = all_("SELECT * FROM feed WHERE project_id=? AND id>? ORDER BY id", project_id, since or 0)
    col = "seen_mcp_at" if channel == "mcp" else "seen_ui_at"
    ex(f"UPDATE feed SET {col}=? WHERE project_id=? AND id>? AND {col} IS NULL", now(), project_id, since or 0)
    return rows


# ------------------------------------------------------------------------------ buy
def buy(project_id: int, offer_id: int) -> dict:
    from .keenable import KeenableError, client
    if offer_project(offer_id) != project_id:
        raise NotFound(f"offer #{offer_id} in project #{project_id}")
    o = offer(offer_id)
    freed = 0
    for w in all_("""SELECT o.id, o.monitor_id FROM offers o JOIN products p ON p.id=o.product_id
                     WHERE p.project_id=? AND o.monitor_id IS NOT NULL""", project_id):
        try:
            client().monitor_delete(w["monitor_id"])
        except KeenableError:
            pass
        ex("UPDATE offers SET monitor_id=NULL, status='active' WHERE id=?", w["id"])
        freed += 1
    with tx() as c:
        c.execute("UPDATE products SET status='bought', updated_at=? WHERE id=?", (now(), o["product_id"]))
        c.execute("UPDATE projects SET status='bought', updated_at=? WHERE id=?", (now(), project_id))
        c.execute("UPDATE jobs SET enabled=0 WHERE project_id=?", (project_id,))
    return {"url": o["url"], "shop": o["shop"], "price_cents": o["price_cents"], "monitors_freed": freed}


def monitors_in_use() -> int:
    r = one("SELECT COUNT(*) AS n FROM offers WHERE monitor_id IS NOT NULL")
    return r["n"] if r else 0
