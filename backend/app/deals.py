"""The deal rule (spec §6.5): plain code, no model. Prices are claims until the history backs them."""
from __future__ import annotations

from typing import Any

DROP_FACTOR = 0.90       # a real drop: ≤ 90% of the lowest earlier price
FAKE_WAS_MARGIN = 1.05   # "was" well above every price we have seen


def _prices(points: list[dict[str, Any]]) -> list[int]:
    return [p["price_cents"] for p in points if p.get("price_cents")]


def trend(points: list[dict[str, Any]]) -> str:
    """Direction of the last few points, oldest → newest."""
    ps = _prices(sorted(points, key=lambda p: p.get("capture_at") or p["observed_at"]))[-4:]
    if len(ps) < 2 or ps[-1] == ps[0]:
        return "flat"
    return "falling" if ps[-1] < ps[0] else "rising"


def is_fake_sale(current: dict[str, Any], history: list[dict[str, Any]]) -> tuple[bool, str]:
    price, was = current.get("price_cents"), current.get("was_price_cents")
    if not price or not was or was <= price:
        return False, ""
    low30 = current.get("lowest_30d_cents")
    if low30 is not None and low30 <= price:
        return True, (f"the shop's own 30-day lowest is €{low30/100:.2f}, so the price has not really dropped "
                      f"from €{was/100:.2f}")
    seen = _prices(history)
    if len(seen) >= 2 and was > FAKE_WAS_MARGIN * max(seen):
        return True, (f"the 'was' price €{was/100:.2f} is above every price we have on record "
                      f"(highest €{max(seen)/100:.2f} over {len(seen)} captures)")
    return False, ""


def verdict(current: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
    """real_drop | fake_sale | flat | too_little_data, with a one-line reason."""
    fake, why = is_fake_sale(current, history)
    if fake:
        return {"verdict": "fake_sale", "reason": why}
    price = current.get("price_cents")
    earlier = [p for p in _prices(history) if p]
    if not price or len(earlier) < 2:
        return {"verdict": "too_little_data", "reason": f"{len(earlier)} earlier price(s) on record"}
    if price <= DROP_FACTOR * min(earlier):
        return {"verdict": "real_drop",
                "reason": f"€{price/100:.2f} is below every earlier price (lowest €{min(earlier)/100:.2f})"}
    return {"verdict": "flat", "reason": f"between €{min(earlier)/100:.2f} and €{max(earlier)/100:.2f} on record"}


def significance(new: dict[str, Any], earlier: list[dict[str, Any]], max_price_cents: int | None,
                 size: str | None) -> tuple[bool, str, str]:
    """Is a new price point worth telling the user? Returns (significant, kind, reason)."""
    price = new.get("price_cents")
    prev = [p for p in earlier if p.get("price_cents")]
    last = prev[-1] if prev else None
    if price and max_price_cents and price <= max_price_cents and last and last["price_cents"] > max_price_cents:
        return True, "under_limit", f"€{price/100:.2f} is now under your limit of €{max_price_cents/100:.2f}"
    if price and prev and price <= DROP_FACTOR * min(p["price_cents"] for p in prev):
        fake, _ = is_fake_sale(new, prev)
        if not fake:
            low = min(p["price_cents"] for p in prev)
            return True, "deal", f"€{price/100:.2f}, down from a lowest-ever €{low/100:.2f} on record"
    if size and last is not None:
        was_in = size.lower() in [s.lower() for s in (last.get("sizes") or [])]
        now_in = size.lower() in [s.lower() for s in (new.get("sizes") or [])]
        if now_in and not was_in:
            return True, "restock", f"size {size} is back in stock"
    return False, "", "nothing significant (only noise, or a 'was' price change)"
