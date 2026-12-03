"""Hour-0 check: confirm your Keenable key can use every feature ShopScout needs.

Usage:  python scripts/check_keenable.py [product_page_url]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
from keenable_client import Keenable, KeenableError  # noqa: E402
from market import OFFER_SCHEMA  # noqa: E402

k = Keenable()  # no cache: we want real answers
url = sys.argv[1] if len(sys.argv) > 1 else None


def check(name, fn):
    try:
        out = fn()
        print(f"[ OK ] {name}")
        return out
    except KeenableError as e:
        tip = {403: "  -> feature not enabled for your org: ask Keenable to enable it",
               402: "  -> out of credits"}.get(e.status, "")
        print(f"[FAIL] {name}: {e.status} {json.dumps(e.body)[:200]}{tip}")


res = check("search", lambda: k.search("Veja Campo sneakers price", max_results=5, cache=False))
if not url and res:
    url = res["results"][0]["url"]
print("       using URL:", url)

check("fetch + schema", lambda: print("      ", json.dumps(
    k.fetch([url], schema=OFFER_SCHEMA, max_chars=3000, cache=False)["results"][0].get("structured"))))
v = check("time-machine versions", lambda: k.tm_versions(url, collapse="month", limit=12, cache=False))
if v:
    print(f"       {len(v.get('versions', []))} archived versions")
    if v.get("versions"):
        check("time-machine fetch", lambda: k.tm_fetch([url], as_of=v["versions"][-1]["acquired_at"],
                                                       max_chars=500, cache=False))
m = check("page monitor create", lambda: k.create_page_monitor(
    url, "price changes", name="shopscout access check"))
if m:
    k.delete_monitor(m["id"])
    print("       (test monitor deleted)")
