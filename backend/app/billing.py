"""The payment hook (spec §11). CREEM lives in server/ (the TypeScript billing service on this branch).

charge(user, action) is called before the paid actions: create_project, promote, a confirmed deal.
For now it always allows. Wiring it up = ask server/ for the user's entitlements and return a CREEM checkout
link instead of ok when the action is locked; the turn response passes that link on.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Charge:
    ok: bool = True
    checkout_url: str | None = None
    reason: str | None = None


def charge(user: dict, action: str, project_id: int | None = None) -> Charge:
    return Charge(ok=True)
