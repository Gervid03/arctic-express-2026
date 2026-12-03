"""Demo data: a shopper key, and a seller with paid credits and three sponsored offers (fake CREEM mode).

    uv run python scripts/seed_demo.py [ads server URL]

Prints the shopper link. Safe to run again: it reuses the same demo seller.
"""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, db, services  # noqa: E402

ADS = (sys.argv[1] if len(sys.argv) > 1 else config.ADS_SERVER_URL or "http://localhost:8787").rstrip("/")

OFFERS = [
    {"title": "Merino Christmas Socks, 3-pack", "url": "https://example.com/nordic-sock-co/merino-xmas", "price_cents": 2900,
     "category": "socks", "keywords": ["christmas", "wool"], "discount_note": "-15%",
     "attributes": {"material": "merino wool", "style": "classic nordic", "ships_to": ["FI", "SE", "DE"]}},
    {"title": "Lapland Down Parka", "url": "https://example.com/nordic-sock-co/lapland-parka", "price_cents": 17900,
     "category": "jacket", "keywords": ["parka", "winter"], "discount_note": None,
     "attributes": {"warmth": "arctic", "length": "long", "waterproof": True, "ships_to": ["FI", "SE"]}},
    {"title": "32GB (2x16GB) DDR5-6000 CL30 kit", "url": "https://example.com/nordic-sock-co/ddr5-32", "price_cents": 10900,
     "category": "ram", "keywords": ["ddr5", "32gb"], "discount_note": "-10%",
     "attributes": {"capacity": "32GB", "type": "DDR5", "speed": 6000, "ships_to": ["FI", "SE", "DE", "HU"]}},
]


def main() -> None:
    db.init()
    _, key = services.create_user("Demo shopper")
    seller_note = "skipped (ads server not reachable)"
    try:
        h = httpx.Client(base_url=ADS, timeout=20)
        k = h.post("/api/auth/login", json={"email": "seller@demo.test"}).raise_for_status().json()["api_key"]
        h.headers["Authorization"] = f"Bearer {k}"
        if h.get("/api/sellers/me").status_code == 404:
            h.post("/api/sellers", json={"name": "Nordic Sock Co", "website": "https://example.com/nordic-sock-co"}).raise_for_status()
        dash = h.get("/api/sellers/me/dashboard").raise_for_status().json()
        if dash["seller"]["balance_credits"] < 10:
            pay = h.post("/api/sellers/me/checkout", json={}).raise_for_status().json()
            if "/dev/checkout/" in pay["checkout_url"]:  # fake CREEM: complete the test payment
                h.post(f"/dev/checkout/{pay['checkout_url'].rsplit('/', 1)[1]}/complete")
                h.post(f"/api/billing/payments/{pay['payment_id']}/sync", json={})
            else:
                print(f"Pay for the seller's credits here (test card 4111 1111 1111 1111): {pay['checkout_url']}")
        have = {o["title"] for o in h.get("/api/sellers/me/offers").json().get("offers", [])}
        for o in OFFERS:
            if o["title"] not in have:
                h.post("/api/sellers/me/offers", json={k2: v for k2, v in o.items() if v is not None}).raise_for_status()
        bal = h.get("/api/sellers/me/dashboard").json()["seller"]["balance_credits"]
        seller_note = f"Nordic Sock Co, {bal} credits, {len(OFFERS)} offers (sign in on /seller as seller@demo.test)"
    except httpx.HTTPError as e:
        seller_note += f": {e}"
    print(f"shopper key: {key}")
    print(f"seller: {seller_note}")


if __name__ == "__main__":
    main()
