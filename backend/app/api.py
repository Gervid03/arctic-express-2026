"""REST for the UI (spec §10.1). Every route but /health and the webhook needs `Authorization: Bearer <key>`."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel

from . import ads, billing, config, services, tracking
from .agent import TurnBusy, run_turn

router = APIRouter()

import time as _time  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

# Changes whenever the server restarts or the UI file changes: open pages reload themselves on a new build.
BUILD = f"{int(_time.time())}-{int((_Path(__file__).resolve().parent.parent / 'ui' / 'index.html').stat().st_mtime)}"


def current_user(authorization: str | None = Header(default=None), key: str | None = Query(default=None)) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip() or key
    u = services.user_by_key(token)
    if not u:
        raise HTTPException(401, "missing or unknown API key (Authorization: Bearer <key>)")
    return u


def _own(user: dict, project_id: int) -> dict:
    try:
        return services.project_for(user["id"], project_id)
    except services.NotFound as e:
        raise HTTPException(404, str(e))


def _turn(project_id: int, message: str, channel: str) -> dict:
    try:
        return run_turn(project_id, "chat", message, channel)
    except TurnBusy as e:
        raise HTTPException(409, str(e))


class NewProject(BaseModel):
    message: str
    title: str | None = None


class Chat(BaseModel):
    message: str


class Note(BaseModel):
    product_id: int | None = None
    text: str


class Buy(BaseModel):
    offer_id: int


class NewUser(BaseModel):
    name: str


@router.get("/health")
def health() -> dict:
    return {"ok": True, "build": BUILD, "monitors_in_use": services.monitors_in_use(), "model": config.MODEL,
            "ads_server": config.ADS_PUBLIC_URL or None,
            "keenable": "fake" if config.KEENABLE_FAKE else ("key" if config.KEENABLE_API_KEY else "keyless")}


@router.post("/users")
def create_user(body: NewUser, x_admin_key: str | None = Header(default=None)) -> dict:
    if not config.ADMIN_KEY or x_admin_key != config.ADMIN_KEY:
        raise HTTPException(403, "admin only (X-Admin-Key)")
    uid, key = services.create_user(body.name)
    return {"user_id": uid, "api_key": key}


@router.get("/projects")
def list_projects(user: dict = Depends(current_user)) -> list[dict]:
    return services.list_projects(user["id"])


@router.post("/projects")
def create_project(body: NewProject, user: dict = Depends(current_user)) -> dict:
    ch = billing.charge(user, "create_project")
    if not ch.ok:
        raise HTTPException(402, {"reason": ch.reason, "checkout_url": ch.checkout_url})
    pid = services.create_project(user["id"], body.title or body.message[:60])
    return {"project_id": pid, **_turn(pid, body.message, "ui")}


@router.get("/projects/{project_id}")
def get_project(project_id: int, user: dict = Depends(current_user)) -> dict:
    _own(user, project_id)
    return services.project_detail(project_id)


@router.get("/projects/{project_id}/candidates")
def get_candidates(project_id: int, status: str | None = None, user: dict = Depends(current_user)) -> list[dict]:
    _own(user, project_id)
    return services.candidates(project_id, status)


@router.get("/projects/{project_id}/sponsored")
def get_sponsored(project_id: int, user: dict = Depends(current_user)) -> dict:
    _own(user, project_id)
    return {"sponsored": ads.sponsored(project_id),
            "note": "Paid placements, matched on category and your hard limits only. Never part of the agent's ranking."}


@router.get("/products/{product_id}")
def get_product(product_id: int, user: dict = Depends(current_user)) -> dict:
    try:
        _own(user, services.product_project(product_id))
        return services.product_detail(product_id)
    except services.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/offers/{offer_id}/history")
def offer_history(offer_id: int, user: dict = Depends(current_user)) -> dict:
    try:
        _own(user, services.offer_project(offer_id))
        o = services.offer(offer_id)
    except services.NotFound as e:
        raise HTTPException(404, str(e))
    from .deals import trend, verdict
    h = services.history(offer_id)
    return {"offer_id": offer_id, "shop": o["shop"], "url": o["url"], "points": h, "trend": trend(h),
            **verdict(o, [p for p in h if p["source"] == "time_machine"] or h[:-1])}


@router.get("/projects/{project_id}/messages")
def get_messages(project_id: int, user: dict = Depends(current_user)) -> list[dict]:
    _own(user, project_id)
    return services.messages(project_id)


@router.post("/projects/{project_id}/chat")
def chat(project_id: int, body: Chat, user: dict = Depends(current_user)) -> dict:
    _own(user, project_id)
    return _turn(project_id, body.message, "ui")


@router.post("/projects/{project_id}/notes")
def add_note(project_id: int, body: Note, user: dict = Depends(current_user)) -> dict:
    _own(user, project_id)
    try:
        return services.add_note(project_id, body.product_id, "user", body.text)
    except services.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/projects/{project_id}/notes")
def get_notes(project_id: int, user: dict = Depends(current_user)) -> list[dict]:
    _own(user, project_id)
    return services.notes(project_id)


@router.get("/projects/{project_id}/feed")
def get_feed(project_id: int, since: int | None = None, user: dict = Depends(current_user)) -> list[dict]:
    _own(user, project_id)
    return services.feed(project_id, since, "ui")


@router.post("/projects/{project_id}/buy")
def buy(project_id: int, body: Buy, user: dict = Depends(current_user)) -> dict:
    _own(user, project_id)
    try:
        return services.buy(project_id, body.offer_id)
    except services.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/projects/{project_id}/turns")
def turns(project_id: int, user: dict = Depends(current_user)) -> list[dict]:
    from .agent.runner import last_turns
    _own(user, project_id)
    return last_turns(project_id)


@router.post("/webhooks/keenable")
async def keenable_webhook(request: Request) -> dict[str, Any]:
    body = await request.body()
    if not tracking.verify_signature({k.lower(): v for k, v in request.headers.items()}, body):
        raise HTTPException(401, "bad signature")
    import json
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(tracking.handle_webhook, json.loads(body or b"{}"))
