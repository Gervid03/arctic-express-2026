"""Sponsored offers from server/ (sellers buy deliveries with CREEM credits; spec §11, docs/seller-ui.md).

Paid offers are matched on the project's category and its hard limits only, come back separately, and never
enter the agent's candidates or ranking.
"""
from __future__ import annotations

import httpx

from . import config, services
from .db import all_, one


_ISO = {"finland": "FI", "suomi": "FI", "sweden": "SE", "norway": "NO", "denmark": "DK", "estonia": "EE",
        "germany": "DE", "hungary": "HU", "france": "FR", "netherlands": "NL", "poland": "PL", "spain": "ES",
        "italy": "IT", "austria": "AT", "united kingdom": "GB", "uk": "GB", "united states": "US", "usa": "US"}


def conditions(project_id: int) -> dict:
    hard: dict = {}
    for c in all_("SELECT kind, value_json FROM constraints WHERE project_id=? AND active=1", project_id):
        v = c["value"]
        if c["kind"] == "max_price" and isinstance(v, (int, float)):
            hard["max_price_cents"] = int(v)
        elif c["kind"] == "ship_to":
            names = v if isinstance(v, list) else [v]
            hard["ship_to"] = sorted({str(n) for n in names} | {_ISO.get(str(n).strip().lower(), str(n)) for n in names})
        elif c["kind"] in ("size", "gender"):
            hard[c["kind"]] = v
    return {"hard": hard, "soft": {}}


def sponsored(project_id: int, slots: int = 2) -> list[dict]:
    if not (config.ADS_SERVER_URL and config.ADS_INTERNAL_KEY):
        return []
    p = one("SELECT id, title, category, status FROM projects WHERE id=?", project_id)
    if not p or p["status"] != "active" or not p["category"]:
        return []  # no category yet: nothing to match fairly
    try:
        r = httpx.post(f"{config.ADS_SERVER_URL.rstrip('/')}/internal/ads/match",
                       headers={"x-internal-key": config.ADS_INTERNAL_KEY},
                       json={"project_ref": project_id, "title": p["title"], "category": p["category"],
                             "conditions": conditions(project_id), "slots": slots}, timeout=8)
        r.raise_for_status()
        return r.json().get("sponsored", [])
    except (httpx.HTTPError, ValueError):
        return []
