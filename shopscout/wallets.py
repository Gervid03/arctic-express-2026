"""Agent wallets: one Creem customer-credit account per ShopScout agent.

Every paid Keenable call is debited from the wallet of the agent that made it, labelled
`agent:category:task` (e.g. `research-agent:keenable_search:proj_12`), so spend can be
summed per agent, per category and per task.

How a call is charged:
  1. before the call: `precheck()` refuses if the agent's wallet is frozen or empty
  2. after the call:  `meter()` writes a pending debit to the local ledger (no added latency)
  3. every ~30 s:     `flush()` posts pending debits to Creem; the idempotency key is the local
                      row id, so retries never double-charge
  4. after a flush:   `check_limits()` raises 50 % / 80 % alerts and freezes at 100 % or on
                      a spending spike
  5. daily:           `sync()` copies balances and new Creem entries into the local database

Amounts are micro-euros (1_000_000 = EUR 1): one Keenable search costs about EUR 0.0037,
which whole euro cents can't represent.

Off unless WALLETS=1 and CREEM_API_KEY is set. A live key also needs CREEM_ALLOW_LIVE=1.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from contextvars import ContextVar

import store
from creem_client import Creem, CreemError, is_test_key

UNIT = "eur_micro"
MICRO = 1_000_000
CREDIT_CATEGORIES = ("alloc", "topup", "transfer_in")
DEFAULT_AGENT = "research-agent"
AGENT_INFO = {
    "research-agent": "Searches, reads and deal-checks products for shoppers (chat, web, MCP).",
    "refresh-agent": "Night shift: re-ranks every project on a schedule.",
    "tracking-agent": "Creates price monitors and snapshots tracked prices.",
}

_ctx: ContextVar[tuple[str, str]] = ContextVar("spend_ctx", default=(DEFAULT_AGENT, "adhoc"))
_client: Creem | None = None
_lock = threading.Lock()


class BudgetExceeded(Exception):
    pass


# --------------------------------------------------------------------- config
def enabled() -> bool:
    key = os.getenv("CREEM_API_KEY", "")
    if os.getenv("WALLETS") != "1" or not key:
        return False
    return is_test_key(key) or os.getenv("CREEM_ALLOW_LIVE") == "1"


def mode() -> str:
    key = os.getenv("CREEM_API_KEY", "")
    if os.getenv("WALLETS") != "1" or not key:
        return "off"
    if not enabled():
        return "off (live key without CREEM_ALLOW_LIVE=1)"
    return "test" if is_test_key(key) else "live"


def creem() -> Creem:
    global _client
    if _client is None:
        _client = Creem()
    return _client


def budgets_eur() -> dict[str, float]:
    """AGENT_BUDGETS='research-agent=300,refresh-agent=150,tracking-agent=50' (EUR / month)."""
    raw = os.getenv("AGENT_BUDGETS", "research-agent=300,refresh-agent=150,tracking-agent=50")
    out = {}
    for part in raw.split(","):
        name, _, eur = part.strip().partition("=")
        if name:
            out[name.strip()] = float(eur or 0)
    return out


def usd_to_micro_eur(usd: float) -> int:
    return round(usd * float(os.getenv("USD_EUR_RATE", "0.86")) * MICRO)


def period() -> str:
    return time.strftime("%Y-%m")


def _clean(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(s))[:60] or "none"


def ref(agent: str, category: str, task: str) -> str:
    return f"{agent}:{category}:{_clean(task)}"


def task_id(prefix: str, *parts) -> str:
    return prefix + "_" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8]


# -------------------------------------------------------------------- context
@contextlib.contextmanager
def spend_as(agent: str | None = None, task: str | None = None):
    """Charge Keenable calls inside this block to `agent`, tagged with `task`."""
    cur_agent, cur_task = _ctx.get()
    token = _ctx.set((agent or cur_agent, task or cur_task))
    try:
        yield
    finally:
        _ctx.reset(token)


def current() -> tuple[str, str]:
    return _ctx.get()


def record_result(kind: str, agent: str | None = None, task: str | None = None) -> None:
    """Something the agent produced (project created, deal checked, alert delivered)."""
    a, t = current()
    with store.db() as c:
        c.execute("INSERT INTO agent_results VALUES (?,?,?,?)",
                  (agent or a, _clean(task or t), kind, time.time()))


# -------------------------------------------------------------------- wallets
def wallet(agent: str) -> dict | None:
    row = store.db().execute("SELECT * FROM wallets WHERE agent=?", (agent,)).fetchone()
    return dict(row) if row else None


def all_wallets() -> list[dict]:
    return [dict(r) for r in store.db().execute("SELECT * FROM wallets ORDER BY agent")]


def _set_wallet(agent: str, **fields) -> None:
    with store.db() as c:
        if not c.execute("SELECT 1 FROM wallets WHERE agent=?", (agent,)).fetchone():
            c.execute("INSERT INTO wallets(agent) VALUES (?)", (agent,))
        for k, v in fields.items():
            c.execute(f"UPDATE wallets SET {k}=? WHERE agent=?", (v, agent))


def _pending_debits(agent: str) -> int:
    row = store.db().execute("SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE agent=? "
                             "AND side='debit' AND state='pending'", (agent,)).fetchone()
    return row["s"]


def available(agent: str) -> int | None:
    w = wallet(agent)
    if not w or w["balance"] is None:
        return None
    return w["balance"] - _pending_debits(agent)


# ------------------------------------------------------------ metering hooks
KEENABLE_CATEGORIES = [
    ("POST", "/v1/search", "keenable_search"),
    ("POST", "/v1/fetch", "keenable_fetch"),
    ("POST", "/v1/time-machine/", "keenable_time_machine"),
    ("POST", "/v1/monitors", "keenable_monitor"),
]


def keenable_category(method: str, path: str) -> str | None:
    for m, prefix, cat in KEENABLE_CATEGORIES:
        if method == m and path.startswith(prefix):
            return cat
    return None


def precheck(method: str, path: str) -> None:
    """Called by the Keenable client before a real (uncached) request."""
    if not enabled() or not keenable_category(method, path):
        return
    agent, _ = current()
    try:
        w = wallet(agent)
    except Exception as e:  # bookkeeping trouble must not block shoppers
        print(f"[wallets] precheck skipped: {e}")
        return
    if not w:
        return  # wallet not set up yet: don't block shoppers
    if w["status"] != "active":
        raise BudgetExceeded(f"The {agent} wallet is {w['status']}"
                             + (f" ({w['status_reason']})" if w["status_reason"] else "") + ".")
    avail = available(agent)
    if avail is not None and avail <= 0:
        raise BudgetExceeded(f"The {agent} wallet is empty.")


def meter(method: str, path: str, response: dict) -> None:
    """Called by the Keenable client after a successful real request."""
    if not enabled():
        return
    cat = keenable_category(method, path)
    if not cat:
        return
    usd = _usage_usd(response)
    if not usd:
        usd = float(os.getenv(f"FALLBACK_USD_{cat.upper()}", "0"))
    amount = usd_to_micro_eur(usd)
    if amount <= 0:
        return
    agent, task = current()
    add_ledger(agent, "debit", amount, cat, task, state="pending", usd=usd)


def _usage_usd(response: dict) -> float:
    """Keenable reports cost at the top (search) or per result (fetch, one per URL)."""
    def cost(u) -> float:
        return float(((u or {}).get("cost") or {}).get("amount") or 0)
    response = response or {}
    usd = cost(response.get("usage"))
    for r in response.get("results") or []:
        if isinstance(r, dict):
            usd += cost(r.get("usage"))
    return usd


def add_ledger(agent: str, side: str, amount: int, category: str, task: str, state: str,
               creem_txn: str | None = None, row_id: str | None = None,
               usd: float | None = None, reference: str | None = None) -> str:
    rid = row_id or uuid.uuid4().hex
    with store.db() as c:
        c.execute("INSERT OR IGNORE INTO ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (rid, agent, side, amount, category, _clean(task),
                   reference or ref(agent, category, task), time.time(), state, creem_txn, None, usd))
    return rid


# -------------------------------------------------------------------- posting
def flush(max_rows: int = 200) -> int:
    """Post pending debits to Creem. Safe to run often and from several threads."""
    if not enabled():
        return 0
    with _lock:
        rows = [dict(r) for r in store.db().execute(
            "SELECT * FROM ledger WHERE state='pending' ORDER BY created LIMIT ?", (max_rows,))]
        touched, posted = set(), 0
        for r in rows:
            w = wallet(r["agent"])
            if not w or not w["account_id"]:
                continue
            try:
                t = creem().debit(w["account_id"], r["amount"], r["reference"], r["id"])
                _set_row(r["id"], state="posted", creem_txn=t.get("id"))
                posted += 1
            except CreemError as e:
                if e.status >= 500 or e.status == 429:
                    break  # Creem trouble: keep pending, retry next flush
                # the money was already spent at Keenable: keep it as unbilled overspend
                _set_row(r["id"], state="rejected", error=f"{e.status} {e.code or e.body}"[:300])
                if e.code == "insufficient_balance":
                    _freeze(r["agent"], "exhausted", "budget used up", remote=True)
            except Exception as e:  # network: retry next flush
                print(f"[wallets] flush paused: {e}")
                break
            touched.add(r["agent"])
        for agent in touched:
            refresh_balance(agent)
            check_limits(agent)
        return posted


def _set_row(rid: str, **fields) -> None:
    with store.db() as c:
        for k, v in fields.items():
            c.execute(f"UPDATE ledger SET {k}=? WHERE id=?", (v, rid))


def refresh_balance(agent: str) -> int | None:
    w = wallet(agent)
    if not w or not w["account_id"]:
        return None
    try:
        b = creem().balance(w["account_id"])
    except Exception as e:
        print(f"[wallets] balance {agent} failed: {e}")
        return None
    bal = int(b.get("balance", 0))
    _set_wallet(agent, balance=bal, balance_at=time.time())
    return bal


# --------------------------------------------------------------------- limits
def _sum(agent: str, where: str, args: tuple = ()) -> int:
    row = store.db().execute(f"SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE agent=? AND {where}",
                             (agent, *args)).fetchone()
    return row["s"]


def allocated(agent: str) -> int:
    credits = _sum(agent, "side='credit' AND state='posted' AND category IN (?,?,?)",
                   CREDIT_CATEGORIES)
    return credits - _sum(agent, "side='debit' AND state='posted' AND category='transfer_out'")


def spent(agent: str, since: float = 0) -> int:
    return _sum(agent, "side='debit' AND category NOT IN ('transfer_out') AND state != 'reversed' "
                       "AND created >= ?", (since,))


def _budget_alert(agent: str, level: str, message: str) -> bool:
    with store.db() as c:
        cur = c.execute("INSERT OR IGNORE INTO budget_alerts VALUES (?,?,?,?,?)",
                        (agent, period(), level, message, time.time()))
        new = cur.rowcount == 1
    if new:
        print(f"[wallets] {level}: {message}")
    return new


def check_limits(agent: str) -> None:
    alloc, used = allocated(agent), spent(agent)
    if alloc > 0:
        pct = used / alloc
        for level, threshold in (("50%", .5), ("80%", .8)):
            if pct >= threshold:
                _budget_alert(agent, level, f"{agent} has used {pct:.0%} of its €{alloc / MICRO:,.2f} budget.")
        if pct >= 1 and (wallet(agent) or {}).get("status") == "active":
            _budget_alert(agent, "100%", f"{agent} used its whole budget and was frozen.")
            _freeze(agent, "frozen", "budget used up", remote=True)
    # spike: today far above the 7-day average
    day = 86400
    today = spent(agent, since=time.time() - day)
    week = spent(agent, since=time.time() - 8 * day) - today
    factor = float(os.getenv("SPIKE_FACTOR", "5"))
    floor = float(os.getenv("SPIKE_MIN_EUR", "5")) * MICRO
    if week > 0 and today > floor and today > factor * week / 7:
        if (wallet(agent) or {}).get("status") == "active":
            _budget_alert(agent, "spike", f"{agent} spent €{today / MICRO:,.2f} today, over "
                                          f"{factor:g}× its daily average. Frozen.")
            _freeze(agent, "frozen", "spending spike", remote=True)


def _freeze(agent: str, status: str, reason: str, remote: bool) -> None:
    w = wallet(agent)
    if remote and w and w["account_id"]:
        try:
            creem().freeze(w["account_id"])
        except CreemError as e:
            print(f"[wallets] freeze {agent} on Creem failed: {e}")
    _set_wallet(agent, status=status, status_reason=reason)


# ---------------------------------------------------------------- admin ops
def setup_agent(agent: str, email: str, eur: float | None = None) -> dict:
    """Create (or find) the Creem customer + credit account and allocate this month's budget."""
    w = wallet(agent) or {}
    c = creem()
    customer_id = w.get("customer_id")
    if not customer_id:
        try:
            customer_id = c.get_customer(email=email)["id"]
        except CreemError as e:
            if e.status != 404:
                raise
            customer_id = c.create_customer(email, name=f"ShopScout {agent}", external_id=agent,
                                            metadata={"kind": "agent", "agent": agent})["id"]
        _set_wallet(agent, customer_id=customer_id)
    account_id = w.get("account_id")
    if not account_id:
        found = [a for a in c.list_accounts(customer_id=customer_id).get("data", [])
                 if a.get("name") == agent and a.get("status") != "closed"]
        account_id = found[0]["id"] if found else c.create_account(customer_id, agent, UNIT)["id"]
        _set_wallet(agent, account_id=account_id, status="active")
    out = {"agent": agent, "customer_id": customer_id, "account_id": account_id}
    if eur:
        out["allocation"] = allocate(agent, eur)
    refresh_balance(agent)
    return out


def allocate(agent: str, eur: float, label: str | None = None) -> dict:
    """Monthly budget credit. Same agent + label twice = one credit (idempotent)."""
    w = _need(agent)
    label = _clean(label or period())
    amount = round(eur * MICRO)
    key = f"alloc-{agent}-{label}"
    t = creem().credit(w["account_id"], amount, ref(agent, "alloc", label), key)
    add_ledger(agent, "credit", amount, "alloc", label, "posted", t.get("id"), row_id=key)
    refresh_balance(agent)
    return {"credited_eur": eur, "transaction": t.get("id")}


def transfer(src: str, dst: str, eur: float, note: str = "") -> dict:
    """Move unused budget between agents in one atomic Creem transaction."""
    a, b = _need(src), _need(dst)
    amount = round(eur * MICRO)
    key = uuid.uuid4().hex
    task = _clean(note or f"to_{dst}")
    reference = f"budget:transfer:{src}->{dst}:{task}"
    t = creem().transfer(a["account_id"], b["account_id"], amount, reference, key)
    add_ledger(src, "debit", amount, "transfer_out", task, "posted", t.get("id"), key + "-out",
               reference=reference)
    add_ledger(dst, "credit", amount, "transfer_in", task, "posted", t.get("id"), key + "-in",
               reference=reference)
    refresh_balance(src)
    refresh_balance(dst)
    return {"moved_eur": eur, "transaction": t.get("id")}


def set_frozen(agent: str, frozen: bool) -> dict:
    w = _need(agent)
    if frozen:
        _freeze(agent, "frozen", "frozen by admin", remote=True)
    else:
        creem().unfreeze(w["account_id"])
        _set_wallet(agent, status="active", status_reason=None)
    return {"agent": agent, "status": wallet(agent)["status"]}


def _need(agent: str) -> dict:
    w = wallet(agent)
    if not w or not w["account_id"]:
        raise ValueError(f"No wallet for {agent}. Run scripts/setup_creem.py first.")
    return w


# ----------------------------------------------------------------------- sync
def sync() -> dict:
    """Daily copy: balance, account status and new ledger entries from Creem."""
    if not enabled():
        return {"synced": 0}
    flush()
    n = 0
    for w in all_wallets():
        if not w["account_id"]:
            continue
        agent = w["agent"]
        refresh_balance(agent)
        try:
            acct = creem().get_account(w["account_id"])
            st = acct.get("status")
            if st in ("frozen", "closed") and w["status"] == "active":
                _set_wallet(agent, status=st, status_reason="changed in Creem")
            elif st == "active" and w["status"] != "active":
                _set_wallet(agent, status="active", status_reason=None)
        except CreemError as e:
            print(f"[wallets] account {agent}: {e}")
        cursor = None
        known_txns = {r["creem_txn"] for r in store.db().execute(
            "SELECT creem_txn FROM ledger WHERE agent=? AND creem_txn IS NOT NULL", (agent,))}
        while True:  # newest first; stop at the first entry we already have
            page = creem().entries(w["account_id"], limit=100, starting_after=cursor)
            data = page.get("data", [])
            fresh = False
            with store.db() as c:
                for e in data:
                    cur = c.execute("INSERT OR IGNORE INTO creem_entries VALUES (?,?,?,?,?,?)",
                                    (e["id"], agent, e["transaction_id"], e["side"],
                                     int(e["amount"]), e["created_at"]))
                    fresh = fresh or cur.rowcount == 1
                    n += cur.rowcount
            for e in data:  # made outside ShopScout (e.g. in the Creem dashboard)
                if e["transaction_id"] not in known_txns:
                    _import_txn(agent, e)
                    known_txns.add(e["transaction_id"])
            if not fresh or not page.get("has_more") or not data:
                break
            cursor = data[-1]["id"]
        check_limits(agent)
    return {"synced": n}


def _import_txn(agent: str, entry: dict) -> None:
    reference = ""
    try:
        reference = creem().get_transaction(entry["transaction_id"]).get("reference", "")
    except Exception:
        pass
    parts = reference.split(":")
    category = parts[1] if len(parts) >= 3 and parts[0] == agent else "external"
    if category == "external" and entry["side"] == "credit":
        category = "topup"
    add_ledger(agent, entry["side"], int(entry["amount"]), category,
               parts[2] if len(parts) >= 3 else "creem", "posted", entry["transaction_id"],
               row_id="creem-" + entry["id"], reference=reference or "creem")


# ------------------------------------------------------------------- webhooks
def verify_webhook(raw: bytes, signature: str) -> bool:
    secret = os.getenv("CREEM_WEBHOOK_SECRET", "")
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def handle_webhook(event: dict) -> None:
    typ, obj = event.get("eventType", ""), event.get("object") or {}
    agent = next((w["agent"] for w in all_wallets()
                  if obj.get("account_id") and w["account_id"] == obj.get("account_id")), None)
    if typ == "credits.consumed" and agent and obj.get("balance_after_minor_units") is not None:
        _set_wallet(agent, balance=int(obj["balance_after_minor_units"]), balance_at=time.time())
    elif typ in ("credits.granted", "credits.auto_recharged") and agent:
        refresh_balance(agent)
    elif typ == "customer_credits.exhausted":
        agent = agent or next((w["agent"] for w in all_wallets()
                               if w["customer_id"] == obj.get("customer_id")), None)
        if agent:
            _budget_alert(agent, "exhausted", f"{agent} ran out of credits on Creem.")
            _set_wallet(agent, status="exhausted", status_reason="no credits left")
    # keep every real-money event for matching invoices to internal spend
    meta = obj.get("metadata") or {}
    with store.db() as c:
        c.execute("INSERT OR IGNORE INTO creem_events VALUES (?,?,?,?,?)",
                  (event.get("id"), typ, time.time(), meta.get("reference") or obj.get("reference"),
                   json.dumps(obj)[:20000]))


# -------------------------------------------------------------------- metrics
RESULT_KINDS = {"research-agent": ("project_created", "deal_checked", "offers_found"),
                "refresh-agent": ("project_refreshed",),
                "tracking-agent": ("tracker_created", "alert_delivered")}


def metrics(days: int = 14) -> dict:
    now, day = time.time(), 86400
    start_today = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    agents = sorted(set(budgets_eur()) | {w["agent"] for w in all_wallets()})
    out, tot_alloc, tot_spent = [], 0, 0
    db = store.db()
    for agent in agents:
        w = wallet(agent) or {}
        alloc, used = allocated(agent), spent(agent)
        last7 = spent(agent, since=now - 7 * day)
        daily_avg = last7 / 7
        series = []
        for i in range(days - 1, -1, -1):
            a, b = start_today - i * day, start_today - (i - 1) * day
            s = db.execute("SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE agent=? AND "
                           "side='debit' AND category!='transfer_out' AND state!='reversed' AND "
                           "created>=? AND created<?", (agent, a, b)).fetchone()["s"]
            series.append({"date": time.strftime("%Y-%m-%d", time.localtime(a)), "eur": s / MICRO})
        cats = {r["category"]: r["s"] / MICRO for r in db.execute(
            "SELECT category, SUM(amount) s, COUNT(*) n FROM ledger WHERE agent=? AND side='debit' "
            "AND category!='transfer_out' AND state!='reversed' GROUP BY category ORDER BY s DESC",
            (agent,))}
        calls = db.execute("SELECT COUNT(*) n FROM ledger WHERE agent=? AND side='debit' AND "
                           "category LIKE 'keenable_%'", (agent,)).fetchone()["n"]
        results = {r["kind"]: r["n"] for r in db.execute(
            "SELECT kind, COUNT(*) n FROM agent_results WHERE agent=? GROUP BY kind", (agent,))}
        n_results = sum(results.values())
        pend = db.execute("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM ledger WHERE agent=? "
                          "AND state='pending'", (agent,)).fetchone()
        rejected = _sum(agent, "state='rejected'")
        reversed_ = _sum(agent, "state='reversed'")
        balance = w.get("balance")
        out.append({
            "agent": agent, "about": AGENT_INFO.get(agent, ""),
            "status": w.get("status") or "not set up", "status_reason": w.get("status_reason"),
            "account_id": w.get("account_id"),
            "balance_eur": None if balance is None else (balance - pend["s"]) / MICRO,
            "balance_at": w.get("balance_at"),
            "allocated_eur": alloc / MICRO, "spent_eur": used / MICRO,
            "used_pct": (used / alloc) if alloc else None,
            "daily_avg_eur": daily_avg / MICRO,
            "days_left": ((balance - pend["s"]) / daily_avg) if balance is not None and daily_avg else None,
            "daily": series, "by_category": cats, "calls": calls,
            "results": results, "results_total": n_results,
            "cost_per_result_eur": (used / n_results / MICRO) if n_results else None,
            "pending": {"count": pend["n"], "eur": pend["s"] / MICRO},
            "unbilled_eur": rejected / MICRO,
            "reversal_pct": (reversed_ / (used + reversed_)) if used + reversed_ else 0,
        })
        tot_alloc += alloc
        tot_spent += used
    alerts = [dict(r) for r in db.execute(
        "SELECT * FROM budget_alerts ORDER BY created DESC LIMIT 30")]
    for a in alerts:
        a["created"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(a["created"]))
    return {"mode": mode(), "unit": UNIT, "period": period(),
            "total_budget_eur": float(os.getenv("TOTAL_BUDGET_EUR", "10000")),
            "allocated_eur": tot_alloc / MICRO, "spent_eur": tot_spent / MICRO,
            "agents": out, "alerts": alerts, "generated": time.strftime("%Y-%m-%d %H:%M")}
