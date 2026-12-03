"""The one place for ShopScout logic. MCP tools, the web API, the agent and the scheduler
all call these functions, so every front door gives the same answers.

Every function takes the shopper's key (`user`) explicitly.
"""
from __future__ import annotations

import hashlib
import os
import time

import market
import store
import wallets
from keenable_client import Keenable, KeenableError

PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
SHOE_WORDS = ("shoe", "sneaker", "boot", "trainer", "sandal", "heel", "loafer")
_k: Keenable | None = None


def k() -> Keenable:
    global _k
    if _k is None:
        if os.getenv("KEENABLE_FAKE") == "1":
            from tests.fake_keenable import FakeKeenable
            _k = FakeKeenable(time_machine_enabled=os.getenv("KEENABLE_FAKE_NO_TM") != "1")
        else:
            _k = Keenable(cache_dir=os.getenv("CACHE_DIR", ".cache"))
            _k.before_call, _k.after_call = wallets.precheck, wallets.meter
    return _k


class UserError(Exception):
    """A problem to show to the shopper (bad key, not their project, …)."""


def keenable_error(e: KeenableError) -> dict:
    if isinstance(e.body, dict) and e.body.get("budget"):
        return {"error": e.body["budget"] + " Ask an admin to top it up.", "status": 402}
    if isinstance(e.body, dict) and e.body.get("code") == "target_blocked":
        return {"error": "This store blocks automated page reading. Try another store's link.",
                "status": 403}
    hints = {402: "Keenable credits ran out.", 403: "This Keenable feature isn't enabled.",
             429: "Rate limited, try again shortly."}
    return {"error": hints.get(e.status, "Keenable request failed."), "status": e.status}


# ------------------------------------------------------------------ profile
def profile(user: str) -> dict:
    p = store.get_user(user)
    if not p:
        raise UserError("Unknown shopper. Connect with your personal URL (…?key=YOUR_KEY).")
    return p


def update_profile(user: str, **patch) -> dict:
    profile(user)
    return store.update_user(user, patch)


def size_for(prof: dict, goal: str) -> str | None:
    g = goal.lower()
    return prof.get("shoe_size") if any(w in g for w in SHOE_WORDS) else prof.get("clothing_size")


def _size_for_product(prof: dict, url: str) -> str | None:
    """Numeric sizes on the page (e.g. 43, 44) -> shoe size; letters (S, M, L) -> clothing size."""
    try:
        o = market.get_offers_for_urls(k(), [url])
        sizes = (o[0].get("sizes_available") or []) if o and "error" not in o[0] else []
    except KeenableError:
        sizes = []
    if sizes:
        numeric = any(str(x).replace(".", "").replace(",", "").isdigit() for x in sizes)
        return prof.get("shoe_size") if numeric else prof.get("clothing_size")
    return prof.get("shoe_size") if any(w in url.lower() for w in SHOE_WORDS) else None


def mcp_link(user: str) -> str:
    return f"{PUBLIC_URL}/mcp?key={user}"


# ------------------------------------------------------------- live market
def find_offers(user: str, product: str, max_price: float | None = None,
                size: str | None = None, max_results: int = 8) -> list[dict]:
    prof = profile(user)
    if max_price is None:
        max_price = prof.get("budget_eur")
    if size is None:
        size = size_for(prof, product)
    with wallets.spend_as(task=wallets.task_id("find", user, product)):
        offers = market.find_offers(k(), product, max_results=max_results, max_price=max_price,
                                    size=size, country_hint=prof.get("country"))
        if offers:
            wallets.record_result("offers_found")
    for o in offers:
        store.add_price_point(o["url"], o["price"])
    return offers


def get_product(user: str, url: str) -> dict:
    profile(user)
    res = market.get_offers_for_urls(k(), [url], live=True)
    if res and "error" not in res[0]:
        store.add_price_point(url, res[0]["price"])
        return res[0]
    return {"url": url, "error": "Not a readable product page."}


def price_history(user: str, url: str, days: int = 180) -> dict:
    profile(user)
    cur = market.get_offers_for_urls(k(), [url])
    ref = cur[0].get("price") if cur and "error" not in cur[0] else None
    hist = market.price_history(k(), url, days=days, reference_price=ref)
    hist["own_snapshots"] = store.price_points(url)
    return hist


def check_deal(user: str, url: str, days: int = 180) -> dict:
    profile(user)
    with wallets.spend_as(task=wallets.task_id("deal", url)):
        d = market.check_deal(k(), url, days=days)
        if d.get("verdict") not in (None, "unknown"):
            wallets.record_result("deal_checked")
    return d


# ------------------------------------------------------------------ scoring
VERDICT_POINTS = {"real_deal": 20, "decent_deal": 10, "normal_price": 5, "fake_discount": -10}
VERDICT_LABEL = {"real_deal": "Real deal", "decent_deal": "Decent deal",
                 "normal_price": "Normal price", "fake_discount": "No real saving",
                 "unknown": "No history"}


def score(c: dict, prof: dict, constraints: dict) -> tuple[float, list[str]]:
    """0–100-ish. Every point has a reason the shopper can read."""
    s, why = 0.0, []
    budget = constraints.get("max_price") or prof.get("budget_eur") or c["price"]
    price_pts = 35 * max(0.0, 1 - c["price"] / budget) if budget else 0
    s += price_pts
    why.append(f"€{c['price']:g} of €{budget:g} budget (+{price_pts:.0f})")

    n, r = c.get("review_count") or 0, c.get("rating") or 0
    damped = (r * n + 4.0 * 20) / (n + 20)  # few reviews pull toward 4.0
    s += 25 * damped / 5
    why.append(f"rating {r or '–'} from {n} reviews → trust {damped:.1f} (+{25 * damped / 5:.0f})")

    v = c.get("verdict")
    if v in VERDICT_POINTS:
        s += VERDICT_POINTS[v]
        why.append(f"{VERDICT_LABEL[v]} ({VERDICT_POINTS[v]:+d})")

    if c.get("brand") and c["brand"] in prof.get("favorite_brands", []):
        s += 10
        why.append("favourite brand (+10)")

    text = " ".join([c.get("product_name") or "", " ".join(c.get("features") or [])]).lower()
    hits = [q for q in constraints.get("qualities", []) if q.lower() in text]
    if hits:
        s += 6 * len(hits)
        why.append("has " + ", ".join(hits) + f" (+{6 * len(hits)})")
    missing = [q for q in constraints.get("qualities", []) if q not in hits]
    if missing:
        why.append("not confirmed: " + ", ".join(missing))

    if c.get("in_stock") is False:
        s -= 30
        why.append("out of stock (−30)")
    return round(s, 1), why


# ----------------------------------------------------------------- projects
def create_project(user: str, goal: str, max_price: float | None = None,
                   qualities: list[str] | None = None, size: str | None = None,
                   refresh: bool = True) -> dict:
    prof = profile(user)
    constraints = {"max_price": max_price or prof.get("budget_eur"),
                   "qualities": [q.strip().lower() for q in (qualities or []) if q.strip()],
                   "size": size or size_for(prof, goal)}
    pid = store.create_project(user, goal, constraints)
    with wallets.spend_as(task=f"proj_{pid}"):
        out = refresh_project(user, pid) if refresh else get_project(user, pid)
        wallets.record_result("project_created")
    return out


def _own_project(user: str, pid: int) -> dict:
    p = store.get_project_row(pid)
    if not p or p["user"] != user:
        raise UserError("Project not found.")
    return p


def refresh_project(user: str, pid: int, deal_checks: int = 6) -> dict:
    prof = profile(user)
    p = _own_project(user, pid)
    with wallets.spend_as(task=f"proj_{pid}"):
        return _refresh_project(user, pid, prof, p, deal_checks)


def _refresh_project(user: str, pid: int, prof: dict, p: dict, deal_checks: int) -> dict:
    cons = p["constraints"]
    query = " ".join([p["goal"], *cons.get("qualities", [])])
    offers = market.find_offers(k(), query, max_results=12, max_price=cons.get("max_price"),
                                size=cons.get("size"), country_hint=prof.get("country"),
                                one_per_store=False)
    # history-based deal check for the cheapest few (Time Machine costs credits)
    for o in sorted(offers, key=lambda x: x["price"])[:deal_checks]:
        try:
            d = market.check_deal(k(), o["url"])
            o["verdict"] = d.get("verdict")
            o["real_savings_vs_median_pct"] = d.get("real_savings_vs_median_pct")
            o["usual_price"] = (d.get("history") or {}).get("stats", {}).get("median")
        except KeenableError:
            o["verdict"] = "unknown"
    cands = []
    for o in offers:
        sc, why = score(o, prof, cons)
        o.update(score=sc, reasons=why, label=VERDICT_LABEL.get(o.get("verdict") or "unknown"))
        store.add_price_point(o["url"], o["price"])
        cands.append(o)
    cands.sort(key=lambda c: c["score"], reverse=True)
    store.save_candidates(pid, cands)
    return get_project(user, pid)


def get_project(user: str, pid: int) -> dict:
    p = _own_project(user, pid)
    cands = store.get_candidates(pid)
    by_store: dict[str, list] = {}
    for c in cands:
        by_store.setdefault(c["store"], []).append(c)
    return {"id": p["id"], "goal": p["goal"], "constraints": p["constraints"],
            "refreshed": p["refreshed"], "candidates": cands,
            "stores": len(by_store), "top_pick": cands[0] if cands else None}


def list_projects(user: str) -> list[dict]:
    profile(user)
    return [{"id": p["id"], "goal": p["goal"], "constraints": p["constraints"],
             "candidates": p["n"], "best_price": p["best"]} for p in store.list_projects(user)]


def delete_project(user: str, pid: int) -> dict:
    _own_project(user, pid)
    store.delete_project(pid)
    return {"deleted": pid}


# ---------------------------------------------------------- tracking/alerts
def track_price(user: str, url: str, target_price: float | None = None,
                back_in_stock: bool = False) -> dict:
    prof = profile(user)
    parts = []
    if target_price is not None:
        parts.append(f"the price drops below {target_price:g}")
    if back_in_stock:
        sz = _size_for_product(prof, url)
        parts.append("the item comes back in stock" + (f" in size {sz}" if sz else ""))
    if not parts:
        parts.append("the price drops or a discount appears")
    watch_for = "Notify when " + " or ".join(parts) + ". Ignore unrelated page changes."
    for t in store.list_trackers(user):  # same item, same rule: reuse it
        if t["url"] == url and t["watch_for"] == watch_for:
            return {"tracking": True, "monitor_id": t["monitor_id"], "watching_for": watch_for,
                    "note": "Already tracking this."}
    with wallets.spend_as("tracking-agent", wallets.task_id("track", user, url)):
        m = k().create_page_monitor(
            url, watch_for, webhook_url=f"{PUBLIC_URL}/keenable-webhook", metadata={"user": user},
            name=f"{user}: {url}"[:200], interval=os.getenv("TRACKER_INTERVAL", "1h"),
            idempotency_key=hashlib.sha1(f"{user}|{url}|{watch_for}".encode()).hexdigest())
        wallets.record_result("tracker_created")
    store.add_tracker(m["id"], user, url, target_price, watch_for,
                      (m.get("webhook") or {}).get("secret"))
    return {"tracking": True, "monitor_id": m["id"], "watching_for": watch_for,
            "note": "First check records a baseline; alerts come on later checks."}


def list_trackers(user: str) -> list[dict]:
    profile(user)
    return store.list_trackers(user)


def stop_tracking(user: str, monitor_id: str) -> dict:
    if store.tracker_owner(monitor_id) != user:
        raise UserError("Not your tracker.")
    try:
        k().delete_monitor(monitor_id)
    except KeenableError as e:
        if e.status != 404:
            raise
    store.delete_tracker(monitor_id)
    return {"stopped": monitor_id}


def _alert_from_change(user: str, monitor_id: str, url: str, version, title, summary,
                       items) -> bool:
    """One alert per monitor version, whichever path (webhook, poll, check now) sees it first."""
    if store.event_seen(f"kv:{monitor_id}:{version}"):
        return False
    store.add_alert(user, monitor_id, url, title, summary, items)
    wallets.record_result("alert_delivered", "tracking-agent", "mon_" + monitor_id)
    return True


def poll_trackers(user: str | None = None) -> int:
    """Pull new page versions from Keenable, so alerts arrive even when Keenable can't reach
    our webhook (no public URL, venue Wi-Fi). Listing versions is free."""
    n = 0
    for t in store.all_trackers(user):
        try:
            vers = k().monitor_versions(t["monitor_id"], limit=10).get("data", [])
        except KeenableError as e:
            print(f"[trackers] {t['monitor_id']}: {e.status}")
            continue
        for v in vers:
            if v.get("version", 1) > 1 and v.get("notified"):
                n += _alert_from_change(t["user"], t["monitor_id"], t["url"], v["version"],
                                        v.get("title"), v.get("summary"), v.get("items"))
    return n


def check_tracker_now(user: str, monitor_id: str, wait_s: float = 45) -> dict:
    """Run a tracker's check right away (a paid Keenable run) and report what it found."""
    if store.tracker_owner(monitor_id) != user:
        raise UserError("Not your tracker.")
    url = next((t["url"] for t in store.list_trackers(user) if t["monitor_id"] == monitor_id), "")
    with wallets.spend_as("tracking-agent", wallets.task_id("track", user, url)):
        run = k().trigger_monitor(monitor_id)
    deadline = time.time() + wait_s
    while run.get("status") in ("queued", "running", "pending") and time.time() < deadline:
        time.sleep(2)
        run = k().get_run(monitor_id, run["id"])
    if run.get("status") != "completed":
        return {"status": run.get("status"), "error": run.get("error"),
                "message": "The check is still running. Alerts will appear when it finishes."}
    ch = run.get("changes") or {}
    alerted = False
    if ch.get("notified"):
        alerted = _alert_from_change(user, monitor_id, url, ch.get("version"), None,
                                     ch.get("summary"), ch.get("items"))
    if ch.get("baseline"):
        msg = "First check done: this is the baseline. Changes show up from the next check."
    elif ch.get("notified"):
        msg = ch.get("summary") or "Your condition was met."
    elif ch.get("changed"):
        msg = "The page changed, but not in a way you asked to be told about."
    else:
        msg = "No change since the last check."
    return {"status": "completed", "changed": bool(ch.get("changed")),
            "notified": bool(ch.get("notified")), "alerted": alerted, "message": msg}


def alerts(user: str, only_new: bool = False) -> list[dict]:
    profile(user)
    return store.list_alerts(user, only_new=only_new)


def add_wishlist(user: str, url: str, note: str = "") -> dict:
    profile(user)
    store.add_wishlist(user, url, note)
    return {"saved": url}


def wishlist(user: str) -> list[dict]:
    profile(user)
    return store.list_wishlist(user)


# ---------------------------------------------------------- scheduler jobs
def refresh_all_projects() -> int:
    n = 0
    for pid in store.all_project_ids():
        p = store.get_project_row(pid)
        try:
            with wallets.spend_as("refresh-agent", f"proj_{pid}"):
                refresh_project(p["user"], pid)
                wallets.record_result("project_refreshed")
            n += 1
        except Exception as e:  # keep the job alive
            print(f"[scheduler] project {pid} failed: {e}")
    return n


def snapshot_tracked_prices() -> int:
    urls = store.tracked_urls()
    if not urls:
        return 0
    n = 0
    for i in range(0, len(urls), 20):
        with wallets.spend_as("tracking-agent", "snapshot_" + time.strftime("%Y%m%d")):
            offers = market.get_offers_for_urls(k(), urls[i:i + 20], live=True)
        for o in offers:
            if "error" not in o:
                store.add_price_point(o["url"], o["price"])
                n += 1
    return n
