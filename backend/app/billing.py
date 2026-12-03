"""The payment hook (spec §11). CREEM lives in server/ (the TypeScript billing service).

charge(user, action) is called before paid actions. For create_project it asks server/ whether the user's plan
has room for another active project (Basic: 3). Over the limit, server/ returns a CREEM checkout link for Plus,
which the API passes on as a 402. If server/ is not configured or can't be reached, the action is allowed:
billing must never take the research demo down.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from . import config
from .db import one


@dataclass
class Charge:
    ok: bool = True
    checkout_url: str | None = None
    reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _active_projects(user_id: int) -> int:
    return one("SELECT COUNT(*) AS n FROM projects WHERE user_id=? AND status='active'", user_id)["n"]


def charge(user: dict, action: str, project_id: int | None = None) -> Charge:
    if action != "create_project" or not (config.ADS_SERVER_URL and config.ADS_INTERNAL_KEY):
        return Charge(ok=True)
    try:
        r = httpx.post(f"{config.ADS_SERVER_URL.rstrip('/')}/internal/entitlements/check",
                       headers={"x-internal-key": config.ADS_INTERNAL_KEY},
                       json={"user_ref": user["id"], "name": user.get("name"), "active_projects": _active_projects(user["id"])},
                       timeout=15)
        r.raise_for_status()
        d = r.json()
    except (httpx.HTTPError, ValueError, KeyError):
        return Charge(ok=True)  # fail open
    if d.get("ok", True):
        return Charge(ok=True, details=d)
    return Charge(ok=False, checkout_url=d.get("checkout_url"), reason=d.get("reason"), details=d)
