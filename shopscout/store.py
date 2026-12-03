"""SQLite storage: users, wishlist, trackers, alerts, projects, candidates, price history."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).with_name("shopscout.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users   (key TEXT PRIMARY KEY, profile TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wishlist(user TEXT, url TEXT, note TEXT, added REAL,
                                    PRIMARY KEY(user, url));
CREATE TABLE IF NOT EXISTS trackers(monitor_id TEXT PRIMARY KEY, user TEXT, url TEXT,
                                    target_price REAL, watch_for TEXT, created REAL,
                                    secret TEXT);
CREATE TABLE IF NOT EXISTS alerts  (id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT,
                                    monitor_id TEXT, url TEXT, title TEXT, summary TEXT,
                                    items TEXT, created REAL, seen INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS webhook_events(id TEXT PRIMARY KEY, received REAL);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, goal TEXT,
                                    constraints TEXT, created REAL, refreshed REAL);
CREATE TABLE IF NOT EXISTS candidates(project_id INTEGER, url TEXT, data TEXT, score REAL,
                                      updated REAL, PRIMARY KEY(project_id, url));
CREATE TABLE IF NOT EXISTS price_points(url TEXT, ts REAL, price REAL);
CREATE TABLE IF NOT EXISTS chats(user TEXT PRIMARY KEY, messages TEXT);
-- agent wallets (Creem customer-credit accounts); amounts in micro-euros (1_000_000 = EUR 1)
CREATE TABLE IF NOT EXISTS wallets(agent TEXT PRIMARY KEY, customer_id TEXT, account_id TEXT,
                                   status TEXT DEFAULT 'active', status_reason TEXT,
                                   balance INTEGER, balance_at REAL);
CREATE TABLE IF NOT EXISTS ledger(id TEXT PRIMARY KEY, agent TEXT, side TEXT, amount INTEGER,
                                  category TEXT, task TEXT, reference TEXT, created REAL,
                                  state TEXT, creem_txn TEXT, error TEXT, usd REAL);
CREATE INDEX IF NOT EXISTS ledger_agent ON ledger(agent, created);
CREATE INDEX IF NOT EXISTS ledger_state ON ledger(state);
CREATE TABLE IF NOT EXISTS creem_entries(id TEXT PRIMARY KEY, agent TEXT, transaction_id TEXT,
                                         side TEXT, amount INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS agent_results(agent TEXT, task TEXT, kind TEXT, created REAL);
CREATE TABLE IF NOT EXISTS budget_alerts(agent TEXT, period TEXT, level TEXT, message TEXT,
                                         created REAL, PRIMARY KEY(agent, period, level));
CREATE TABLE IF NOT EXISTS creem_events(id TEXT PRIMARY KEY, type TEXT, created REAL,
                                        reference TEXT, object TEXT);
"""


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def seed_users(path: str | Path) -> None:
    users = json.loads(Path(path).read_text())
    with db() as c:
        for key, profile in users.items():
            c.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (key, json.dumps(profile)))


def get_user(key: str) -> dict | None:
    row = db().execute("SELECT profile FROM users WHERE key=?", (key,)).fetchone()
    return json.loads(row["profile"]) if row else None


def update_user(key: str, patch: dict) -> dict:
    prof = get_user(key) or {}
    prof.update({k: v for k, v in patch.items() if v is not None})
    with db() as c:
        c.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (key, json.dumps(prof)))
    return prof


def add_wishlist(user: str, url: str, note: str = "") -> None:
    with db() as c:
        c.execute("INSERT OR REPLACE INTO wishlist VALUES (?,?,?,?)", (user, url, note, time.time()))


def list_wishlist(user: str) -> list[dict]:
    rows = db().execute("SELECT url, note FROM wishlist WHERE user=? ORDER BY added DESC", (user,))
    return [dict(r) for r in rows]


def add_tracker(monitor_id: str, user: str, url: str, target: float | None, watch_for: str,
                secret: str | None) -> None:
    with db() as c:
        c.execute("INSERT OR REPLACE INTO trackers VALUES (?,?,?,?,?,?,?)",
                  (monitor_id, user, url, target, watch_for, time.time(), secret))


def list_trackers(user: str) -> list[dict]:
    rows = db().execute("SELECT monitor_id, url, target_price, watch_for, created FROM trackers "
                        "WHERE user=? ORDER BY created DESC", (user,))
    out = [dict(r) for r in rows]
    for r in out:
        r["created"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"]))
    return out


def all_trackers(user: str | None = None) -> list[dict]:
    q, args = "SELECT monitor_id, user, url FROM trackers", ()
    if user:
        q, args = q + " WHERE user=?", (user,)
    return [dict(r) for r in db().execute(q, args)]


def tracker_secret(monitor_id: str) -> str | None:
    row = db().execute("SELECT secret FROM trackers WHERE monitor_id=?", (monitor_id,)).fetchone()
    return row["secret"] if row else None


def all_secrets() -> list[str]:
    return [r["secret"] for r in db().execute("SELECT DISTINCT secret FROM trackers") if r["secret"]]


def tracker_owner(monitor_id: str) -> str | None:
    row = db().execute("SELECT user FROM trackers WHERE monitor_id=?", (monitor_id,)).fetchone()
    return row["user"] if row else None


def delete_tracker(monitor_id: str) -> None:
    with db() as c:
        c.execute("DELETE FROM trackers WHERE monitor_id=?", (monitor_id,))


def event_seen(event_id: str) -> bool:
    """Returns True if already processed; otherwise records it."""
    with db() as c:
        if c.execute("SELECT 1 FROM webhook_events WHERE id=?", (event_id,)).fetchone():
            return True
        c.execute("INSERT INTO webhook_events VALUES (?,?)", (event_id, time.time()))
    return False


def add_alert(user: str, monitor_id: str, url: str, title: str | None,
              summary: str | None, items: list | None) -> None:
    with db() as c:
        c.execute("INSERT INTO alerts(user, monitor_id, url, title, summary, items, created) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (user, monitor_id, url, title, summary, json.dumps(items or []), time.time()))


def list_alerts(user: str, only_new: bool = False) -> list[dict]:
    q = "SELECT * FROM alerts WHERE user=?" + (" AND seen=0" if only_new else "") + \
        " ORDER BY created DESC LIMIT 50"
    rows = [dict(r) for r in db().execute(q, (user,))]
    with db() as c:
        c.execute("UPDATE alerts SET seen=1 WHERE user=?", (user,))
    for r in rows:
        r["items"] = json.loads(r["items"] or "[]")
        r["created"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"]))
    return rows


# ------------------------------------------------------------------ projects
def create_project(user: str, goal: str, constraints: dict) -> int:
    with db() as c:
        cur = c.execute("INSERT INTO projects(user, goal, constraints, created) VALUES (?,?,?,?)",
                        (user, goal, json.dumps(constraints), time.time()))
        return cur.lastrowid


def get_project_row(pid: int) -> dict | None:
    r = db().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["constraints"] = json.loads(d["constraints"] or "{}")
    return d


def list_projects(user: str) -> list[dict]:
    rows = db().execute("SELECT p.*, COUNT(c.url) AS n, MIN(json_extract(c.data,'$.price')) AS best "
                        "FROM projects p LEFT JOIN candidates c ON c.project_id=p.id "
                        "WHERE p.user=? GROUP BY p.id ORDER BY p.created DESC", (user,))
    out = []
    for r in rows:
        d = dict(r)
        d["constraints"] = json.loads(d["constraints"] or "{}")
        out.append(d)
    return out


def all_project_ids() -> list[int]:
    return [r["id"] for r in db().execute("SELECT id FROM projects")]


def save_candidates(pid: int, cands: list[dict]) -> None:
    now = time.time()
    with db() as c:
        c.execute("DELETE FROM candidates WHERE project_id=?", (pid,))
        for cd in cands:
            c.execute("INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,?)",
                      (pid, cd["url"], json.dumps(cd), cd["score"], now))
        c.execute("UPDATE projects SET refreshed=? WHERE id=?", (now, pid))


def get_candidates(pid: int) -> list[dict]:
    rows = db().execute("SELECT data FROM candidates WHERE project_id=? ORDER BY score DESC", (pid,))
    return [json.loads(r["data"]) for r in rows]


def delete_project(pid: int) -> None:
    with db() as c:
        c.execute("DELETE FROM candidates WHERE project_id=?", (pid,))
        c.execute("DELETE FROM projects WHERE id=?", (pid,))


# ------------------------------------------------------------- price points
def add_price_point(url: str, price: float) -> None:
    with db() as c:
        c.execute("INSERT INTO price_points VALUES (?,?,?)", (url, time.time(), price))


def price_points(url: str) -> list[dict]:
    rows = db().execute("SELECT ts, price FROM price_points WHERE url=? ORDER BY ts", (url,))
    return [{"date": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"])), "price": r["price"]}
            for r in rows]


def tracked_urls() -> list[str]:
    return [r["url"] for r in db().execute("SELECT DISTINCT url FROM trackers")]


# --------------------------------------------------------------------- chats
def get_chat(user: str) -> list:
    r = db().execute("SELECT messages FROM chats WHERE user=?", (user,)).fetchone()
    return json.loads(r["messages"]) if r else []


def save_chat(user: str, messages: list) -> None:
    with db() as c:
        c.execute("INSERT OR REPLACE INTO chats VALUES (?,?)", (user, json.dumps(messages[-40:])))


def count_new_alerts(user: str) -> int:
    return db().execute("SELECT COUNT(*) FROM alerts WHERE user=? AND seen=0", (user,)).fetchone()[0]
