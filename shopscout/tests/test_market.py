import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import market
from fake_keenable import FakeKeenable, SHOP

k = FakeKeenable()
offers = market.find_offers(k, "Veja Campo", max_price=130, size="38")
print("offers:", [(o["store"], o["price"]) for o in offers])
assert [o["store"] for o in offers] == ["footway.fi", "zalando.fi"]  # reddit filtered, 135 > budget

assert market._to_number("1.299,00") == 1299.0 and market._to_number("1,299.00") == 1299.0
assert market._to_number("49,90") == 49.9 and market._to_number("1,299") == 1299.0

h = market.price_history(k, SHOP[0], reference_price=119)
print("history:", [(p["date"], p["price"]) for p in h["points"]], h["stats"])
assert h["stats"]["min"] == 99.0 and h["stats"]["median"] == 120.0

d = market.check_deal(k, SHOP[0])
print("deal:", d["verdict"], d["reasons"])
assert d["verdict"] == "fake_discount"   # 119 vs usual 120, 'was 150' inflated
print("ALL MARKET TESTS PASSED")
