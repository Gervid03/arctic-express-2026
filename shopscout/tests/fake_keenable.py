"""Offline fake of the Keenable API, for tests, simulations and building without credits.

It mimics the response shapes of /v1/search, /v1/fetch (with schema), /v1/time-machine/*
and /v1/monitors, using a small fake catalog.
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from keenable_client import Keenable, KeenableError  # noqa: E402

# url -> product data. "hist" = weekly archived price text, newest first.
CATALOG = {
    # --- sneakers (Alice) ---------------------------------------------------------
    "https://www.zalando.fi/veja-campo": dict(
        kw="sneakers veja campo white", name="Veja Campo White", brand="Veja", price=119.0,
        was=150.0, sizes=["37", "38", "39"], rating=4.6, reviews=812,
        hist=["119,00 €", "120,00 € Free shipping over 50 €", "120,00 €", "99,00 € sale 120,00 €",
              "120,00 €", "120,00 €"]),
    "https://www.footway.fi/veja-campo": dict(
        kw="sneakers veja campo white", name="Veja Campo White", brand="Veja", price=89.95,
        sizes=["38", "40"], rating=4.5, reviews=133,
        hist=["89,95 €", "119,95 €", "119,95 €", "124,95 €", "119,95 €", "119,95 €"]),
    "https://www.sneakersnstuff.com/veja-campo": dict(
        kw="sneakers veja campo white", name="Veja Campo White", brand="Veja", price=135.0,
        sizes=["38", "41"], rating=4.7, reviews=55, hist=["135,00 €"] * 6),
    "https://www.arket.com/white-leather-sneakers": dict(
        kw="sneakers white minimalist", name="Arket Leather Sneakers", brand="Arket", price=99.0,
        sizes=["36", "37"], rating=4.2, reviews=40, hist=["99,00 €"] * 6),
    # --- hiking (Bob) -------------------------------------------------------------
    "https://www.xxl.fi/salomon-x-ultra-4-gtx": dict(
        kw="hiking boots salomon x ultra gtx waterproof", name="Salomon X Ultra 4 GTX",
        brand="Salomon", price=129.0, was=189.0, sizes=["43", "44", "45"], rating=4.7, reviews=2210,
        hist=["129,00 €", "189,00 €", "189,00 €", "169,00 €", "189,00 €", "189,00 €"]),
    "https://www.partioaitta.fi/salomon-x-ultra-4-gtx": dict(
        kw="hiking boots salomon x ultra gtx waterproof", name="Salomon X Ultra 4 GTX",
        brand="Salomon", price=179.9, sizes=["44"], in_stock=False, rating=4.8, reviews=301,
        hist=["179,90 €"] * 6),
    "https://www.bergfreunde.fi/arcteryx-beta-jacket": dict(
        kw="jacket shell arcteryx beta gore-tex rain", name="Arc'teryx Beta Jacket",
        brand="Arc'teryx", price=420.0, was=450.0, sizes=["M", "L"], rating=4.8, reviews=640,
        hist=["420,00 €", "450,00 €", "450,00 €", "450,00 €", "450,00 €", "450,00 €"]),
    "https://www.varusteleka.com/fjallraven-keb-jacket": dict(
        kw="jacket shell fjallraven keb rain", name="Fjallraven Keb Jacket", brand="Fjallraven",
        price=279.0, was=399.0, sizes=["L", "XL"], rating=4.6, reviews=210,
        hist=["279,00 €", "279,00 €", "289,00 €", "279,00 €", "279,00 €", "279,00 €"]),
    # --- city jackets (Alice, size S) -----------------------------------------------
    "https://www.arket.com/wool-blend-coat": dict(
        kw="jacket coat winter wool city warm", name="Arket Wool-Blend Coat", brand="Arket",
        price=189.0, sizes=["XS", "S", "M"], rating=4.4, reviews=210,
        features=["wool", "warm", "recycled"], hist=["189,00 €"] * 6),
    "https://www.zalando.fi/rains-long-jacket": dict(
        kw="jacket rain city waterproof", name="Rains Long Jacket", brand="Rains", price=89.0,
        was=129.0, sizes=["S", "M"], rating=4.5, reviews=1530, features=["waterproof", "light"],
        hist=["89,00 €", "89,00 €", "95,00 €", "89,00 €", "89,00 €", "89,00 €"]),
    "https://www.boozt.com/fi/cos-padded-jacket": dict(
        kw="jacket winter padded city warm", name="COS Padded Jacket", brand="COS", price=135.0,
        was=175.0, sizes=["S", "M"], rating=4.3, reviews=96,
        features=["warm", "water-repellent", "recycled"],
        hist=["135,00 €", "175,00 €", "175,00 €", "175,00 €", "175,00 €", "175,00 €"]),
    "https://www.zalando.fi/patagonia-down-sweater": dict(
        kw="jacket winter down warm outdoor city", name="Patagonia Down Sweater",
        brand="Patagonia", price=199.0, was=249.0, sizes=["S", "L"], rating=4.8, reviews=3100,
        features=["down", "warm", "recycled", "light"],
        hist=["199,00 €", "249,00 €", "249,00 €", "229,00 €", "249,00 €", "249,00 €"]),
    "https://www.stockmann.com/marimekko-parka": dict(
        kw="jacket parka winter warm city waterproof", name="Marimekko Parka", brand="Marimekko",
        price=320.0, sizes=["S"], rating=4.6, reviews=44, features=["warm", "waterproof"],
        hist=["320,00 €"] * 6),
    "https://www.hm.com/fi/puffer-jacket": dict(
        kw="jacket winter puffer warm city", name="H&M Puffer Jacket", brand="H&M", price=59.99,
        sizes=["S", "M", "L"], rating=3.9, reviews=12, features=["warm"],
        hist=["59,99 €", "59,99 €", "49,99 €", "59,99 €", "59,99 €", "59,99 €"]),
    "https://www.ellos.fi/budget-winter-jacket": dict(
        kw="jacket winter warm city", name="Ellos Winter Jacket", brand="Ellos", price=79.0,
        was=99.0, sizes=["M", "L"], rating=4.1, reviews=88, features=["warm"],
        in_stock=False, hist=["79,00 €"] * 6),
    # --- page with no archive (Time Machine 'not captured') -------------------------
    "https://www.newshop.fi/brand-new-item": dict(
        kw="newshop", name="New item", brand="X", price=50.0, sizes=[], hist=[]),
}
NOISE = ["https://www.reddit.com/r/sneakers/best", "https://www.youtube.com/watch?v=review"]
DATES = ["2026-11-30", "2026-11-02", "2026-10-05", "2026-09-07", "2026-08-03", "2026-07-06"]

# Backwards-compatible names used by tests/test_market.py
SHOP = ["https://www.zalando.fi/veja-campo", "https://www.footway.fi/veja-campo",
        NOISE[0], "https://www.sneakersnstuff.com/veja-campo"]


class FakeKeenable(Keenable):
    def __init__(self, time_machine_enabled: bool = True):
        self.calls = []
        self.tm_enabled = time_machine_enabled
        self.monitors = {}

    def _request(self, method, path, body=None, params=None, cache=False, headers=None, retries=0):
        self.calls.append((method, path))
        if path == "/v1/search":
            words = {w.rstrip("s") for w in body["query"].lower().split()}
            scored = sorted(((len(words & {w.rstrip("s") for w in p["kw"].split()}), u)
                             for u, p in CATALOG.items()), reverse=True)
            hits = [u for s, u in scored if s > 0][: body.get("max_results", 10)]
            return {"query": body["query"], "results": [{"url": u, "title": CATALOG.get(u, {}).get("name", "Discussion")}
                                                        for u in NOISE + hits]}
        if path == "/v1/fetch":
            out = []
            for u in body["urls"]:
                p = CATALOG.get(u)
                if not p:
                    out.append({"url": u, "title": "Forum thread", "content": "...",
                                "structured": {"is_product_page": False}, "image": None})
                    continue
                st = {"is_product_page": True, "product_name": p["name"], "brand": p["brand"],
                      "price": p["price"], "currency": "EUR", "in_stock": p.get("in_stock", True),
                      "sizes_available": p["sizes"], "rating": p.get("rating"),
                      "review_count": p.get("reviews"), "features": p.get("features", [])}
                if p.get("was"):
                    st["original_price"] = p["was"]
                out.append({"url": u, "title": p["name"], "content": "", "structured": st,
                            "image": None})
            return {"results": out}
        if path.startswith("/v1/time-machine") and not self.tm_enabled:
            raise KeenableError(403, {"error": "Feature not enabled"})
        if path == "/v1/time-machine/versions":
            hist = CATALOG.get(body["url"], {}).get("hist", [])
            return {"url": body["url"], "versions": [{"acquired_at": d + "T10:00:00Z"}
                                                     for d in DATES[: len(hist)]]}
        if path == "/v1/time-machine/fetch":
            hist = CATALOG[body["urls"][0]]["hist"]
            txt = hist[DATES.index(body["as_of"][:10])]
            return {"as_of": body["as_of"], "results": [{
                "status": "ok", "acquired_at": body["as_of"],
                "content": f"{CATALOG[body['urls'][0]]['name']} {txt} Related item 9,99 €"}]}
        if path == "/v1/monitors" and method == "POST":
            mid = f"mon_fake{len(self.monitors) + 1:03d}"
            self.monitors[mid] = body
            return {"id": mid, "type": body.get("type", "search"), "status": "active",
                    "webhook": {"secret": "whsec_dGVzdHNlY3JldHRlc3RzZWNyZXQ="}}
        if path.endswith("/versions") and path.startswith("/v1/monitors/"):
            return {"data": [{"id": "ver_1", "version": 1, "notified": False}], "has_more": False}
        if path.endswith("/trigger") or "/runs/" in path:
            mid = path.split("/")[3]
            return {"id": "mrun_fake", "monitor_id": mid, "status": "completed",
                    "changes": {"changed": False, "notified": False, "baseline": False, "version": 1}}
        if method == "DELETE" and path.startswith("/v1/monitors/"):
            if self.monitors.pop(path.rsplit("/", 1)[1], None) is None:
                raise KeenableError(404, {"error": "not found"})
            return {}
        raise AssertionError(f"unexpected call {method} {path}")
