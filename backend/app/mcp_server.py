"""MCP for client agents (spec §10.2): the same service, for someone's own Claude/ChatGPT/Cursor.

Connect with the streamable-HTTP URL `https://<host>/mcp/?key=<api key>` (or the Authorization header).
"""
from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from starlette.concurrency import run_in_threadpool

from . import ads, billing, services
from .agent import TurnBusy, run_turn

mcp = FastMCP(
    "Arctic Express shopping research",
    instructions=(
        "A shopping research service. Your human says what they want, as vaguely as they like; this service keeps a "
        "project per purchase, shows a deliberately varied set of real products from real shops, narrows it from their "
        "reactions, checks price history (fake sales included) and tracks the ones they keep. Start with "
        "create_project(request). Pass the returned `questions` on to your human and send their answers back with "
        "chat(). Use add_note for a reaction to one candidate; notes are read on the next chat turn. Poll "
        "get_updates for price drops and restocks."
    ),
    streamable_http_path="/",
    stateless_http=True,
)


def _user(ctx: Context) -> dict:
    req = ctx.request_context.request
    key = None
    if req is not None:
        key = req.query_params.get("key") or (req.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    u = services.user_by_key(key)
    if not u:
        raise ValueError("unknown API key: connect with /mcp/?key=<your key>")
    return u


def _project(ctx: Context, project_id: int) -> dict:
    u = _user(ctx)
    services.project_for(u["id"], project_id)
    return u


def _out(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


@mcp.tool()
async def list_projects(ctx: Context) -> str:
    """List your human's shopping projects with their status, candidate count and unread updates."""
    u = _user(ctx)
    return _out(await run_in_threadpool(services.list_projects, u["id"]))


@mcp.tool()
async def create_project(request: str, ctx: Context) -> str:
    """Start a shopping project from a request in plain words ("a warm winter jacket for Lapland, under €200").
    Takes 20-90 s: the research agent searches real shops and returns a varied first set of candidates,
    plus one or two questions to pass on to your human."""
    u = _user(ctx)
    ch = billing.charge(u, "create_project")
    if not ch.ok:
        return _out({"error": "payment_required", "checkout_url": ch.checkout_url, "reason": ch.reason,
                     "short_url": ch.details.get("short_url"),
                     "next": "Give your human short_url to pay, then call create_project again."})
    from .api import turn_budget
    why = turn_budget(u["id"])
    if why:
        return _out({"error": "limit", "message": why})
    pid = await run_in_threadpool(services.create_project, u["id"], request[:60])
    resp = await run_in_threadpool(run_turn, pid, "chat", request, "mcp")
    return _out({"project_id": pid, **resp})


@mcp.tool()
async def chat(project_id: int, message: str, ctx: Context) -> str:
    """Send your human's words (answers, reactions, new wishes) to the project's research agent. Returns its reply,
    the candidate changes, and questions you should pass on to your human. Takes up to ~90 s."""
    u = _project(ctx, project_id)
    from .api import turn_budget
    why = turn_budget(u["id"])
    if why:
        return _out({"error": "limit", "message": why})
    try:
        return _out(await run_in_threadpool(run_turn, project_id, "chat", message, "mcp"))
    except TurnBusy as e:
        return _out({"error": "busy", "message": str(e)})


@mcp.tool()
async def add_note(project_id: int, product_id: int, text: str, ctx: Context) -> str:
    """Record your human's reaction to one candidate ("too short", "love the colour"). Stored at once; the agent
    reads it on the next chat turn."""
    _project(ctx, project_id)
    return _out(await run_in_threadpool(services.add_note, project_id, product_id, "user", text))


@mcp.tool()
async def get_candidates(project_id: int, ctx: Context) -> str:
    """The project's candidates: product, attributes, best offer (price, shop, URL, trend, fake-sale flag), status.
    `sponsored` holds paid placements, always labeled, matched on category and hard limits only, never ranked with
    the candidates: tell your human which is which."""
    _project(ctx, project_id)
    cands = await run_in_threadpool(services.candidates, project_id)
    return _out({"candidates": cands, "sponsored": await run_in_threadpool(ads.sponsored, project_id)})


@mcp.tool()
async def get_product(product_id: int, ctx: Context) -> str:
    """One product with all its offers across shops, their price histories, and the notes on it."""
    u = _user(ctx)
    services.project_for(u["id"], services.product_project(product_id))
    return _out(await run_in_threadpool(services.product_detail, product_id))


@mcp.tool()
async def get_price_history(offer_id: int, ctx: Context) -> str:
    """Price points of one offer (Time Machine captures and our own checks), oldest first."""
    u = _user(ctx)
    services.project_for(u["id"], services.offer_project(offer_id))
    return _out(await run_in_threadpool(services.history, offer_id))


@mcp.tool()
async def get_updates(project_id: int, ctx: Context, since: int | None = None) -> str:
    """What happened without being asked: verified price drops, restocks, prices under the limit. Pass the last
    feed id you saw as `since`."""
    _project(ctx, project_id)
    return _out(await run_in_threadpool(services.feed, project_id, since, "mcp"))


@mcp.tool()
async def buy(project_id: int, offer_id: int, ctx: Context) -> str:
    """Your human decided: returns the shop link for this offer, marks the project bought and stops its tracking.
    No automatic checkout; give the link to your human."""
    _project(ctx, project_id)
    return _out(await run_in_threadpool(services.buy, project_id, offer_id))
