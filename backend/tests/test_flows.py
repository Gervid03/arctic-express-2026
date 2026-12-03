"""Offline tests: fake Keenable, and a scripted stand-in for the model that calls the real tools."""
import json
import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["KEENABLE_FAKE"] = "1"
os.environ["SCHEDULER"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, deals, services, tracking  # noqa: E402
from app.agent import runner  # noqa: E402
from app.main import app  # noqa: E402


def tool(turn, name):
    return next(t for t in turn.tools() if t.name == name)


def scripted_loop(turn, context):
    """What a good first turn does: axes, a spread of candidates, a reply with a question."""
    if "## Candidates\n(none yet)" in context:
        tool(turn, "set_axes").call({"axes": [{"name": "warmth", "values": ["light", "mid", "arctic"]},
                                              {"name": "length", "values": ["hip", "knee", "long"]}]})
        found = json.loads(tool(turn, "find_candidates").call({"query": "winter jacket", "n": 6}))
        tool(turn, "add_candidates").call({"items": [{"ref": f["ref"], "reason": "spread"} for f in found]})
        tool(turn, "respond").call({"message": "Here are 6 jackets.", "questions": [
            {"kind": "decide", "text": "How warm should it be?", "axis": "warmth"}]})
    else:
        cands = services.candidates(turn.project_id)
        sorel = next(c for c in cands if c["brand"] == "Sorel")
        kids = next(c for c in cands if c["brand"] == "Reima")
        tool(turn, "eliminate").call({"product_ids": [kids["product_id"]], "reason": "it's a kids' jacket"})
        tool(turn, "upsert_hypothesis").call({"statement": "wants a long warm coat", "confidence": 0.6,
                                              "evidence": {"notes": [], "why": "liked the Sorel"}, "asked": True})
        tool(turn, "promote").call({"product_id": sorel["product_id"], "reason": "you liked it"})
        tool(turn, "respond").call({"message": "Promoted the Sorel."})
    return 100, 50


@pytest.fixture(scope="module")
def api():
    runner.run_loop = scripted_loop
    with TestClient(app) as c:
        uid, key = services.create_user("tester")
        c.headers["Authorization"] = f"Bearer {key}"
        yield c


def test_auth_required(api):
    assert TestClient(app).get("/projects").status_code == 401


def test_full_flow(api):
    r = api.post("/projects", json={"message": "a jacket"})
    assert r.status_code == 200, r.text
    first = r.json()
    pid = first["project_id"]
    assert first["questions"][0]["axis"] == "warmth"
    assert len([c for c in first["candidate_changes"] if c["change"] == "added"]) == 6

    cands = api.get(f"/projects/{pid}/candidates").json()
    assert len(cands) == 6 and all(c["best_offer"]["price_cents"] for c in cands)
    sorel = next(c for c in cands if c["brand"] == "Sorel")
    # the zio.fi Sorel shows "was €219" while its own 30-day lowest is today's price: a fake sale
    assert sorel["best_offer"]["fake_sale"] is True

    note = api.post(f"/projects/{pid}/notes", json={"product_id": sorel["product_id"], "text": "love this one"}).json()
    assert note["snapshot"]["name"].startswith("Sorel")

    second = api.post(f"/projects/{pid}/chat", json={"message": "the long black one is nice"}).json()
    assert {c["change"] for c in second["candidate_changes"]} >= {"eliminated", "shortlisted"}
    assert services.unseen_notes(pid) == []  # the turn read the note

    detail = api.get(f"/products/{sorel['product_id']}").json()
    assert len(detail["offers"]) == 2  # zio.fi + zalando: one product, two offers
    assert any(o["monitor_id"] for o in detail["offers"])
    zio = next(o for o in detail["offers"] if "zio.fi" in o["url"])
    hist = api.get(f"/offers/{zio['offer_id']}/history").json()
    assert hist["verdict"] == "fake_sale"

    proj = api.get(f"/projects/{pid}").json()
    assert proj["hypotheses"][0]["asked_at"]

    bought = api.post(f"/projects/{pid}/buy", json={"offer_id": zio["offer_id"]}).json()
    assert bought["url"].startswith("https://zio.fi") and bought["monitors_freed"] >= 1
    assert api.get("/health").json()["monitors_in_use"] == 0


def test_deal_rule():
    hist = [{"price_cents": 15000, "observed_at": "a"}, {"price_cents": 14900, "observed_at": "b"}]
    sig, kind, _ = deals.significance({"price_cents": 12900}, hist, None, None)
    assert sig and kind == "deal"
    sig, _, _ = deals.significance({"price_cents": 14900, "was_price_cents": 30000}, hist, None, None)
    assert not sig  # only the "was" price changed
    sig, kind, _ = deals.significance({"price_cents": 9900}, [{"price_cents": 11000}], 10000, None)
    assert sig and kind == "under_limit"
    sig, kind, _ = deals.significance({"price_cents": 11000, "sizes": ["M"]}, [{"price_cents": 11000, "sizes": ["S"]}], None, "M")
    assert sig and kind == "restock"
    assert deals.verdict({"price_cents": 14900, "was_price_cents": 21900}, hist + [{"price_cents": 14900}])["verdict"] == "fake_sale"


def test_webhook_unknown_offer(api):
    r = api.post("/webhooks/keenable", json={"type": "monitor.page.changed", "data": {"monitor": {"id": "nope"}}})
    assert r.status_code == 200 and r.json()["matched"] is False


def test_signature():
    import base64, hashlib, hmac, time
    from app import config
    config.KEENABLE_WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"k" * 24).decode()
    body, ts = b'{"a":1}', str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"k" * 24, f"m1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    assert tracking.verify_signature({"webhook-id": "m1", "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"}, body)
    assert not tracking.verify_signature({"webhook-id": "m1", "webhook-timestamp": ts, "webhook-signature": "v1,AAAA"}, body)
    config.KEENABLE_WEBHOOK_SECRET = ""


def test_signup_and_caps(api):
    from app import config
    r = TestClient(app).post("/signup", json={"name": "Judge"})
    assert r.status_code == 200
    k = r.json()["api_key"]
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {k}"
    assert c.get("/me").json()["messages_left_today"] == config.MAX_TURNS_PER_USER_PER_DAY
    old = config.MAX_TURNS_PER_USER_PER_DAY
    config.MAX_TURNS_PER_USER_PER_DAY = 0
    try:
        assert c.post("/projects", json={"message": "a jacket"}).status_code == 429
    finally:
        config.MAX_TURNS_PER_USER_PER_DAY = old
    old_ip = config.SIGNUPS_PER_IP_PER_HOUR
    config.SIGNUPS_PER_IP_PER_HOUR = 1
    try:
        assert TestClient(app).post("/signup", json={}).status_code == 429
    finally:
        config.SIGNUPS_PER_IP_PER_HOUR = old_ip


def test_billing_fail_open_and_402(monkeypatch):
    """create_project: unreachable ads server → allowed; a full plan → 402 with the checkout link."""
    import httpx
    from app import billing, config

    user = {"id": 1, "name": "x"}
    monkeypatch.setattr(config, "ADS_SERVER_URL", "")
    assert billing.charge(user, "create_project").ok  # not configured
    monkeypatch.setattr(config, "ADS_SERVER_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(config, "ADS_INTERNAL_KEY", "k")
    assert billing.charge(user, "create_project").ok  # unreachable → fail open

    class R:
        def raise_for_status(self): pass
        def json(self): return {"ok": False, "reason": "full", "checkout_url": "https://c", "short_url": "s"}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: R())
    ch = billing.charge(user, "create_project")
    assert not ch.ok and ch.checkout_url == "https://c" and ch.details["short_url"] == "s"
    assert billing.charge(user, "chat").ok  # only create_project is gated
