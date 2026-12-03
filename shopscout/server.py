"""ShopScout server: one process, two front doors, one core.

  /mcp?key=USER        front door 2: the shopper's own AI (Claude, ChatGPT, Cursor…) over MCP
  /  and /api/*        front door 1: the web UI and its chat agent
  /keenable-webhook    price-change events from Keenable page monitors
  /creem-webhook       Creem events (credits consumed/exhausted, checkouts, refunds)
  /budgets             admin dashboard for the agent wallets (needs ADMIN_KEY)
  scheduler            background jobs (SCHEDULER=1)

Everything calls services.py, so both doors always agree.
Run:  python server.py     (KEENABLE_FAKE=1 for offline mode)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_request
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse

load_dotenv()

import agent  # noqa: E402
import services  # noqa: E402
import store  # noqa: E402
import wallets  # noqa: E402
from keenable_client import KeenableError  # noqa: E402

ROOT = Path(__file__).parent
store.seed_users(os.getenv("USERS_FILE", ROOT / "users.json"))

mcp = FastMCP(
    "ShopScout",
    instructions=(
        "Personal shopping assistant for the connected shopper. Call get_my_profile first and "
        "respect their size, budget and brands. If a request is vague (e.g. 'jacket'), ask at "
        "most 2 short questions (use, key qualities), then call create_project. Use find_offers "
        "for a specific product, check_deal before calling something a good deal (say 'no real "
        "saving' when the old price was never charged), and track_price when they'd rather wait. "
        "Show the store URL next to every price."
    ),
)


# =================================================================== MCP door
def me() -> str:
    return get_http_request().query_params.get("key", "")


def _safe(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except KeenableError as e:
        return services.keenable_error(e)
    except services.UserError as e:
        raise ValueError(str(e))


@mcp.tool
def get_my_profile() -> dict:
    """The shopper's name, sizes, budget, preferred brands, country and style."""
    return _safe(services.profile, me())


@mcp.tool
def update_my_profile(budget_eur: float | None = None, shoe_size: str | None = None,
                      clothing_size: str | None = None, favorite_brands: list[str] | None = None,
                      style: str | None = None) -> dict:
    """Save preferences the shopper mentions."""
    return _safe(services.update_profile, me(), budget_eur=budget_eur, shoe_size=shoe_size,
                 clothing_size=clothing_size, favorite_brands=favorite_brands, style=style)


@mcp.tool
def find_offers(product: str, max_price: float | None = None, size: str | None = None,
                max_results: int = 8) -> list[dict] | dict:
    """Live offers for a specific product across stores (price, original price, stock, sizes,
    rating, URL), in the shopper's size and budget by default. In stock first, cheapest first."""
    return _safe(services.find_offers, me(), product, max_price, size, max_results)


@mcp.tool
def get_product(url: str) -> dict:
    """Read one product page now: price, original price, stock, sizes, rating."""
    return _safe(services.get_product, me(), url)


@mcp.tool
def price_history(url: str, days: int = 180) -> dict:
    """Past prices of a product page from archived snapshots."""
    return _safe(services.price_history, me(), url, days)


@mcp.tool
def check_deal(url: str, days: int = 180) -> dict:
    """Is the current price/discount real? Verdict: real_deal, decent_deal, normal_price,
    fake_discount (= no real saving: the old price was never charged), unknown."""
    return _safe(services.check_deal, me(), url, days)


@mcp.tool
def create_project(goal: str, max_price: float | None = None,
                   qualities: list[str] | None = None) -> dict:
    """Start a shopping project (e.g. 'winter jacket', qualities ['warm','recycled']) after
    clarifying what the shopper needs. Searches stores, checks price history, ranks candidates
    with readable reasons."""
    return _safe(services.create_project, me(), goal, max_price, qualities)


@mcp.tool
def list_my_projects() -> list[dict]:
    """The shopper's shopping projects with candidate counts and best price."""
    return _safe(services.list_projects, me())


@mcp.tool
def get_project(project_id: int) -> dict:
    """Ranked candidates of one project, with scores and reasons."""
    return _safe(services.get_project, me(), project_id)


@mcp.tool
def refresh_project(project_id: int) -> dict:
    """Re-search and re-rank a project now."""
    return _safe(services.refresh_project, me(), project_id)


@mcp.tool
def track_price(url: str, target_price: float | None = None, back_in_stock: bool = False) -> dict:
    """Watch a product page; alert when below target_price or back in stock. Checks hourly."""
    return _safe(services.track_price, me(), url, target_price, back_in_stock)


@mcp.tool
def list_my_trackers() -> list[dict]:
    """Products the shopper is tracking."""
    return _safe(services.list_trackers, me())


@mcp.tool
def stop_tracking(monitor_id: str) -> dict:
    """Stop tracking a product."""
    try:
        return services.stop_tracking(me(), monitor_id)
    except services.UserError as e:
        return {"error": str(e)}


@mcp.tool
def get_my_alerts(only_new: bool = False) -> list[dict]:
    """Price-drop and back-in-stock alerts."""
    return _safe(services.alerts, me(), only_new)


@mcp.tool
def add_to_wishlist(url: str, note: str = "") -> dict:
    """Save a product to the wishlist."""
    return _safe(services.add_wishlist, me(), url, note)


@mcp.tool
def get_my_wishlist() -> list[dict]:
    """The shopper's saved products."""
    return _safe(services.wishlist, me())


# =================================================================== web door
def _user(req: Request) -> str:
    return req.headers.get("x-user-key") or req.query_params.get("key", "")


async def _api(req: Request, fn):
    try:
        body = await req.json() if req.method in ("POST", "PUT") else {}
    except ValueError:
        body = {}
    try:
        # Keenable calls take seconds: run them on a worker thread so one slow request
        # (a deal check, a chat turn) doesn't freeze every other request
        out = await run_in_threadpool(fn, _user(req), body)
        return JSONResponse(json.loads(json.dumps(out, default=str)))
    except services.UserError as e:
        return JSONResponse({"error": str(e)}, status_code=403 if "Unknown" in str(e) else 404)
    except KeenableError as e:
        return JSONResponse(services.keenable_error(e), status_code=502)
    except (TypeError, KeyError, ValueError) as e:
        return JSONResponse({"error": f"Bad request: {e}"}, status_code=400)


def route(path: str, methods: list[str]):
    def deco(fn):
        async def handler(req: Request):
            return await _api(req, lambda u, b: fn(u, b, req))
        handler.__name__ = fn.__name__
        mcp.custom_route(path, methods=methods)(handler)
        return fn
    return deco


@route("/api/me", ["GET"])
def api_me(u, b, r):
    return {**services.profile(u), "key": u, "mcp_url": services.mcp_link(u)}


@route("/api/me", ["PUT"])
def api_me_update(u, b, r):
    allowed = {"budget_eur", "shoe_size", "clothing_size", "favorite_brands", "style", "country"}
    return services.update_profile(u, **{k: v for k, v in b.items() if k in allowed})


@route("/api/offers", ["POST"])
def api_offers(u, b, r):
    return services.find_offers(u, b["product"], b.get("max_price"), b.get("size"))


@route("/api/deal", ["POST"])
def api_deal(u, b, r):
    return services.check_deal(u, b["url"])


@route("/api/history", ["POST"])
def api_history(u, b, r):
    return services.price_history(u, b["url"])


@route("/api/projects", ["GET"])
def api_projects(u, b, r):
    return services.list_projects(u)


@route("/api/projects", ["POST"])
def api_project_create(u, b, r):
    return services.create_project(u, b["goal"], b.get("max_price"), b.get("qualities"))


@route("/api/projects/{pid:int}", ["GET"])
def api_project(u, b, r):
    return services.get_project(u, r.path_params["pid"])


@route("/api/projects/{pid:int}/refresh", ["POST"])
def api_project_refresh(u, b, r):
    return services.refresh_project(u, r.path_params["pid"])


@route("/api/projects/{pid:int}/delete", ["POST"])
def api_project_delete(u, b, r):
    return services.delete_project(u, r.path_params["pid"])


@route("/api/track", ["POST"])
def api_track(u, b, r):
    return services.track_price(u, b["url"], b.get("target_price"), bool(b.get("back_in_stock")))


@route("/api/trackers", ["GET"])
def api_trackers(u, b, r):
    return services.list_trackers(u)


@route("/api/trackers/check", ["POST"])
def api_tracker_check(u, b, r):
    return services.check_tracker_now(u, b["monitor_id"])


@route("/api/trackers/stop", ["POST"])
def api_tracker_stop(u, b, r):
    return services.stop_tracking(u, b["monitor_id"])


@route("/api/alerts", ["GET"])
def api_alerts(u, b, r):
    return services.alerts(u)


@route("/api/alerts/count", ["GET"])
def api_alert_count(u, b, r):
    services.profile(u)
    return {"new": store.count_new_alerts(u)}


@route("/api/wishlist", ["GET"])
def api_wishlist(u, b, r):
    return services.wishlist(u)


@route("/api/wishlist", ["POST"])
def api_wishlist_add(u, b, r):
    return services.add_wishlist(u, b["url"], b.get("note", ""))


@route("/api/chat", ["POST"])
def api_chat(u, b, r):
    return agent.chat(u, b["message"])


@route("/api/chat", ["GET"])
def api_chat_history(u, b, r):
    return agent.history(u)


@route("/api/chat/reset", ["POST"])
def api_chat_reset(u, b, r):
    services.profile(u)
    agent.reset(u)
    return {"ok": True}


# -------- demo helpers (offline mode or DEMO_TOOLS=1 only): user switcher + fake price drop
DEMO = os.getenv("KEENABLE_FAKE") == "1" or os.getenv("DEMO_TOOLS") == "1"


@route("/api/demo/users", ["GET"])
def api_demo_users(u, b, r):
    if not DEMO:
        raise services.UserError("Demo tools are off.")
    users = json.loads(Path(os.getenv("USERS_FILE", ROOT / "users.json")).read_text())
    return [{"key": k, "name": v.get("name", k)} for k, v in users.items()]


@route("/api/demo/price-drop", ["POST"])
def api_demo_drop(u, b, r):
    """Pretend Keenable saw a price drop on the shopper's newest tracker (stage demo)."""
    if not DEMO:
        raise services.UserError("Demo tools are off.")
    trackers = services.list_trackers(u)
    if not trackers:
        raise services.UserError("Track something first.")
    t = trackers[0]
    target = t.get("target_price")
    new = round(target * 0.95, 2) if target else None
    summary = (f"Price dropped to €{new:g}, below your €{target:g} target." if target
               else "The item is back in stock in your size.")
    store.add_alert(u, t["monitor_id"], t["url"], None, summary, [summary])
    return {"ok": True, "summary": summary}


@mcp.custom_route("/", methods=["GET"])
async def ui(_: Request):
    return FileResponse(ROOT / "ui" / "index.html")


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "agent": "claude" if os.getenv("ANTHROPIC_API_KEY") else "demo",
                         "keenable": "fake" if os.getenv("KEENABLE_FAKE") == "1" else "live",
                         "wallets": wallets.mode()})


# ============================================================ agent budgets
def _admin_ok(req: Request) -> bool:
    want = os.getenv("ADMIN_KEY", "")
    got = req.headers.get("x-admin-key", "")
    return bool(want) and hmac.compare_digest(want, got)


def admin_route(path: str, methods: list[str]):
    def deco(fn):
        async def handler(req: Request):
            if not _admin_ok(req):
                return JSONResponse({"error": "Admin key required."}, status_code=401)
            try:
                body = await req.json() if req.method == "POST" else {}
            except ValueError:
                body = {}
            try:
                out = await run_in_threadpool(fn, body, req)
                return JSONResponse(json.loads(json.dumps(out, default=str)))
            except (ValueError, KeyError, TypeError) as e:
                return JSONResponse({"error": str(e)}, status_code=400)
            except Exception as e:  # Creem errors etc.
                return JSONResponse({"error": str(e)[:300]}, status_code=502)
        handler.__name__ = fn.__name__
        mcp.custom_route(path, methods=methods)(handler)
        return fn
    return deco


@admin_route("/api/budgets", ["GET"])
def api_budgets(b, r):
    return wallets.metrics()


@admin_route("/api/budgets/sync", ["POST"])
def api_budgets_sync(b, r):
    return {"posted": wallets.flush(), **wallets.sync()}


@admin_route("/api/budgets/{agent}/freeze", ["POST"])
def api_budget_freeze(b, r):
    return wallets.set_frozen(r.path_params["agent"], True)


@admin_route("/api/budgets/{agent}/unfreeze", ["POST"])
def api_budget_unfreeze(b, r):
    return wallets.set_frozen(r.path_params["agent"], False)


@admin_route("/api/budgets/{agent}/allocate", ["POST"])
def api_budget_allocate(b, r):
    return wallets.allocate(r.path_params["agent"], float(b["eur"]), b.get("label") or None)


@admin_route("/api/budgets/transfer", ["POST"])
def api_budget_transfer(b, r):
    return wallets.transfer(b["from"], b["to"], float(b["eur"]), b.get("note", ""))


@mcp.custom_route("/budgets", methods=["GET"])
async def budgets_page(_: Request):
    return FileResponse(ROOT / "ui" / "budgets.html")


@mcp.custom_route("/creem-webhook", methods=["POST"])
async def creem_webhook(request: Request) -> JSONResponse:
    raw = await request.body()
    if not wallets.verify_webhook(raw, request.headers.get("creem-signature", "")):
        return JSONResponse({"error": "invalid signature"}, status_code=401)
    try:
        event = json.loads(raw)
    except ValueError:
        return JSONResponse({"error": "bad json"}, status_code=400)
    if store.event_seen("creem:" + str(event.get("id"))):
        return JSONResponse({"ok": True, "duplicate": True})
    wallets.handle_webhook(event)
    return JSONResponse({"ok": True})


# ===================================================================== webhook
def verify_signature(secret: str, body: bytes, msg_id: str, ts: str, sig_header: str) -> bool:
    """Standard Webhooks: HMAC-SHA256 over '<id>.<timestamp>.<body>', key = b64 after 'whsec_'."""
    if not secret or not secret.startswith("whsec_") or not ts.isdigit():
        return False
    if abs(time.time() - int(ts)) > 300:
        return False
    key = base64.b64decode(secret[len("whsec_"):])
    expected = base64.b64encode(
        hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    for entry in sig_header.split():
        version, _, sig = entry.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            return True
    return False


@mcp.custom_route("/keenable-webhook", methods=["POST"])
async def keenable_webhook(request: Request) -> JSONResponse:
    raw = await request.body()
    h = request.headers
    msg_id, ts, sig = h.get("webhook-id", ""), h.get("webhook-timestamp", ""), h.get("webhook-signature", "")
    try:
        event = json.loads(raw)
    except ValueError:
        return JSONResponse({"error": "bad json"}, status_code=400)
    data = event.get("data") or {}
    monitor_id = data.get("monitor_id") or (data.get("monitor") or {}).get("id", "")
    secrets = [s for s in [store.tracker_secret(monitor_id)] if s] or store.all_secrets()
    if os.getenv("WEBHOOK_SKIP_VERIFY") != "1" and not any(
            verify_signature(s, raw, msg_id, ts, sig) for s in secrets):
        return JSONResponse({"error": "invalid signature"}, status_code=401)
    if store.event_seen(event.get("id") or msg_id):
        return JSONResponse({"ok": True, "duplicate": True})
    if event.get("type") == "monitor.page.changed":
        page = data.get("page") or {}
        changes = (data.get("run") or {}).get("changes") or {}
        user = (event.get("metadata") or {}).get("user") or store.tracker_owner(monitor_id)
        if user:
            services._alert_from_change(
                user, monitor_id, page.get("url", ""),
                changes.get("version") or page.get("version") or event.get("id") or msg_id,
                page.get("title"), page.get("summary") or changes.get("summary"),
                page.get("items") or changes.get("items"))
    elif event.get("type") == "monitor.disabled":
        print(f"[keenable] monitor disabled: {monitor_id}")
    return JSONResponse({"ok": True})


if __name__ == "__main__":
    import scheduler
    if os.getenv("SCHEDULER") == "1":
        scheduler.start()
    scheduler.start_wallets()
    mcp.run(transport="http", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), path="/mcp")
