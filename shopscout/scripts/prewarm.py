"""Cache Keenable responses for your demo products so the live demo is instant and can't fail.

Usage: python scripts/prewarm.py            (reads demo_products.json)
Cached responses live in .cache/ for CACHE_TTL hours (default 6). Re-run before the pitch.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
import market  # noqa: E402
from keenable_client import Keenable, KeenableError  # noqa: E402

k = Keenable(cache_dir=os.getenv("CACHE_DIR", ".cache"), cache_ttl_s=24 * 3600)
urls = json.loads(Path("demo_products.json").read_text())["urls"]

for url in urls:
    print("\n==", url)
    try:
        offer = market.get_offers_for_urls(k, [url])
        print("  current:", json.dumps(offer[0] if offer else None)[:300])
        ref = offer[0].get("price") if offer and "error" not in offer[0] else None
        market.get_offers_for_urls(k, [url], live=True)  # same call check_deal makes
        hist = market.price_history(k, url, reference_price=ref)
        print("  history:", [(p["date"], p["price"]) for p in hist["points"]], hist.get("stats"))
    except KeenableError as e:
        print("  ERROR", e.status, e.body)
