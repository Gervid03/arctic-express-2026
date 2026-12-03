"""Agent wallets against an in-memory fake of Creem's customer-credits API.

Usage: python -m pytest tests/test_wallets.py -q
"""
import hashlib
import hmac
import json
import re
import uuid

import httpx
import pytest

import creem_client
import store
import wallets
from keenable_client import Keenable, KeenableError


class FakeCreem:
    """Just enough of Creem: customers, accounts, credit/debit/transfer, entries, freeze."""

    def __init__(self):
        self.customers, self.accounts, self.txns, self.entries = {}, {}, {}, []
        self.idem = {}
        self.fail_next_debits = 0
        self.debit_calls = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        p, m = req.url.path, req.method
        body = json.loads(req.content) if req.content else {}
        q = dict(req.url.params)
        if m == "POST" and p == "/v1/customers":
            cid = "cust_" + uuid.uuid4().hex[:8]
            self.customers[cid] = {"id": cid, **body}
            return httpx.Response(200, json=self.customers[cid])
        if m == "GET" and p == "/v1/customers":
            for c in self.customers.values():
                if c["email"] == q.get("email"):
                    return httpx.Response(200, json=c)
            return httpx.Response(404, json={"message": "not found"})
        if m == "POST" and p == "/v1/customer-credits/accounts":
            aid = "acct_" + uuid.uuid4().hex[:8]
            self.accounts[aid] = {"id": aid, "customer_id": body["customer_id"], "name": body["name"],
                                  "unit_label": body["unit_label"], "status": "active",
                                  "balance": int(body.get("initial_balance") or 0)}
            return httpx.Response(201, json=self.accounts[aid])
        if m == "GET" and p == "/v1/customer-credits/accounts":
            data = [a for a in self.accounts.values()
                    if not q.get("customer_id") or a["customer_id"] == q["customer_id"]]
            return httpx.Response(200, json={"object": "list", "data": data, "has_more": False})
        if m == "POST" and p == "/v1/customer-credits/transactions":
            return self._post(body["idempotency_key"], body["reference"],
                              [(e["account_id"], e["side"], int(e["amount"])) for e in body["entries"]])
        mt = re.fullmatch(r"/v1/customer-credits/transactions/([^/]+)", p)
        if m == "GET" and mt:
            return httpx.Response(200, json=self.txns[mt.group(1)])
        ma = re.fullmatch(r"/v1/customer-credits/accounts/([^/]+)(?:/(\w+))?", p)
        if ma:
            aid, action = ma.groups()
            a = self.accounts[aid]
            if action is None:
                return httpx.Response(200, json=a)
            if action == "balance":
                return httpx.Response(200, json={"balance": str(a["balance"]), "updated_at": "now"})
            if action in ("freeze", "unfreeze"):
                a["status"] = "frozen" if action == "freeze" else "active"
                return httpx.Response(200, json=a)
            if action == "entries":
                data = [e for e in reversed(self.entries) if e["account_id"] == aid]
                return httpx.Response(200, json={"object": "list", "data": data, "has_more": False})
            if action in ("credit", "debit"):
                if action == "debit":
                    self.debit_calls += 1
                    if self.fail_next_debits:
                        self.fail_next_debits -= 1
                        return httpx.Response(503, json={"message": "try later"})
                return self._post(body["idempotency_key"], body["reference"],
                                  [(aid, action, int(body["amount"]))])
        return httpx.Response(404, json={"message": f"no route {m} {p}"})

    def _post(self, key, reference, legs):
        if key in self.idem:
            return httpx.Response(201, json=self.txns[self.idem[key]])
        for aid, side, amt in legs:
            a = self.accounts[aid]
            if a["status"] != "active":
                return httpx.Response(422, json={"code": "account_frozen", "message": "frozen"})
            if side == "debit" and a["balance"] < amt:
                return httpx.Response(422, json={"code": "insufficient_balance", "message": "no"})
        tid = "txn_" + uuid.uuid4().hex[:8]
        entries = []
        for aid, side, amt in legs:
            self.accounts[aid]["balance"] += amt if side == "credit" else -amt
            e = {"id": "ent_" + uuid.uuid4().hex[:8], "transaction_id": tid, "account_id": aid,
                 "side": side, "amount": str(amt), "created_at": "2026-12-03T10:00:00Z"}
            self.entries.append(e)
            entries.append(e)
        self.txns[tid] = {"id": tid, "reference": reference, "idempotency_key": key, "entries": entries}
        self.idem[key] = tid
        return httpx.Response(201, json=self.txns[tid])


@pytest.fixture
def creem(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setenv("WALLETS", "1")
    monkeypatch.setenv("CREEM_API_KEY", "creem_test_dummy")
    monkeypatch.setenv("USD_EUR_RATE", "1")
    monkeypatch.setenv("SPIKE_MIN_EUR", "1000")
    fake = FakeCreem()
    client = creem_client.Creem(transport=httpx.MockTransport(fake.handler))
    monkeypatch.setattr(creem_client.time, "sleep", lambda s: None)
    monkeypatch.setattr(wallets, "_client", client)
    for agent in ("research-agent", "tracking-agent"):
        wallets.setup_agent(agent, f"ops+{agent}@example.com", eur=1.0)
    return fake


def search_response(usd=0.004):
    return {"results": [], "usage": {"cost": {"amount": usd, "currency": "usd"}}}


def test_guard_live_key_needs_opt_in(monkeypatch):
    monkeypatch.setenv("WALLETS", "1")
    monkeypatch.setenv("CREEM_API_KEY", "creem_LIVEKEY")
    monkeypatch.delenv("CREEM_ALLOW_LIVE", raising=False)
    assert not wallets.enabled()
    monkeypatch.setenv("CREEM_API_KEY", "creem_test_x")
    assert wallets.enabled() and wallets.mode() == "test"


def test_setup_is_idempotent(creem):
    wallets.setup_agent("research-agent", "ops+research-agent@example.com", eur=1.0)
    wallets.allocate("research-agent", 1.0)  # same month label -> same idempotency key
    assert len(creem.customers) == 2 and len(creem.accounts) == 2
    assert wallets.wallet("research-agent")["balance"] == 1_000_000
    assert wallets.allocated("research-agent") == 1_000_000


def test_meter_and_flush_labels_and_debits(creem):
    with wallets.spend_as(task="proj_12"):
        wallets.meter("POST", "/v1/search", search_response(0.004))
    wallets.meter("GET", "/v1/monitors", search_response())  # free call: not charged
    assert wallets.available("research-agent") == 1_000_000 - 4000
    assert wallets.flush() == 1
    t = list(creem.txns.values())[-1]
    assert t["reference"] == "research-agent:keenable_search:proj_12"
    assert wallets.wallet("research-agent")["balance"] == 996_000


def test_fetch_cost_is_summed_per_result(creem):
    per_url = {"usage": {"cost": {"amount": 0.004, "currency": "usd"}}}
    wallets.meter("POST", "/v1/fetch", {"results": [per_url, per_url, {"status": "error"}]})
    assert wallets.available("research-agent") == 1_000_000 - 8000


def test_flush_retries_without_double_charging(creem):
    creem.fail_next_debits = 4  # outlasts the client's own 3 retries
    wallets.meter("POST", "/v1/fetch", search_response(0.01))
    assert wallets.flush() == 0  # 503: stays pending
    assert creem.debit_calls == 4
    assert wallets.flush() == 1
    assert wallets.flush() == 0
    assert creem.accounts[wallets.wallet("research-agent")["account_id"]]["balance"] == 990_000


def test_alerts_then_freeze_at_budget(creem):
    with wallets.spend_as("tracking-agent", "track_x"):
        for _ in range(3):
            wallets.meter("POST", "/v1/monitors", search_response(0.3))
    wallets.flush()
    levels = {r["level"] for r in store.db().execute("SELECT level FROM budget_alerts")}
    assert {"50%", "80%"} <= levels
    with wallets.spend_as("tracking-agent"):
        wallets.meter("POST", "/v1/monitors", search_response(0.3))  # 1.2 > 1.0
    wallets.flush()
    w = wallets.wallet("tracking-agent")
    assert w["status"] in ("frozen", "exhausted")
    rej = store.db().execute("SELECT COUNT(*) n FROM ledger WHERE state='rejected'").fetchone()["n"]
    assert rej == 1  # spent at Keenable but Creem refused: kept as unbilled overspend
    with wallets.spend_as("tracking-agent"), pytest.raises(wallets.BudgetExceeded):
        wallets.precheck("POST", "/v1/monitors")
    wallets.precheck("POST", "/v1/search")  # other agents keep working


def test_blocked_call_never_reaches_keenable(creem, monkeypatch):
    wallets.set_frozen("research-agent", True)
    hits = []
    k = Keenable(api_key="kn_x")
    k.http = httpx.Client(base_url="https://k", transport=httpx.MockTransport(
        lambda r: hits.append(r) or httpx.Response(200, json=search_response())))
    k.before_call, k.after_call = wallets.precheck, wallets.meter
    with pytest.raises(KeenableError) as e:
        k.search("jacket", cache=False)
    assert e.value.status == 402 and "frozen" in e.value.body["budget"] and not hits
    wallets.set_frozen("research-agent", False)
    k.search("jacket", cache=False)
    assert len(hits) == 1 and wallets.available("research-agent") == 996_000


def test_transfer_moves_budget(creem):
    wallets.transfer("research-agent", "tracking-agent", 0.25, "more tracking")
    assert wallets.wallet("research-agent")["balance"] == 750_000
    assert wallets.wallet("tracking-agent")["balance"] == 1_250_000
    assert wallets.allocated("tracking-agent") == 1_250_000
    assert wallets.allocated("research-agent") == 750_000


def test_sync_imports_credits_made_in_creem(creem):
    aid = wallets.wallet("research-agent")["account_id"]
    creem._post("dash-1", "manual top-up", [(aid, "credit", 500_000)])
    out = wallets.sync()
    assert out["synced"] >= 1
    assert wallets.allocated("research-agent") == 1_500_000
    assert wallets.wallet("research-agent")["balance"] == 1_500_000
    assert wallets.sync()["synced"] == 0


def test_metrics_cost_per_result(creem):
    with wallets.spend_as(task="proj_1"):
        wallets.meter("POST", "/v1/search", search_response(0.01))
        wallets.meter("POST", "/v1/fetch", search_response(0.03))
        wallets.record_result("project_created")
    wallets.flush()
    m = {a["agent"]: a for a in wallets.metrics()["agents"]}["research-agent"]
    assert m["spent_eur"] == pytest.approx(0.04)
    assert m["cost_per_result_eur"] == pytest.approx(0.04)
    assert m["by_category"] == {"keenable_fetch": pytest.approx(0.03), "keenable_search": pytest.approx(0.01)}
    assert m["daily"][-1]["eur"] == pytest.approx(0.04)


def test_webhook_signature_and_exhausted(creem, monkeypatch):
    monkeypatch.setenv("CREEM_WEBHOOK_SECRET", "whsecret")
    raw = json.dumps({"id": "evt_1", "eventType": "customer_credits.exhausted",
                      "object": {"customer_id": wallets.wallet("tracking-agent")["customer_id"]}}).encode()
    sig = hmac.new(b"whsecret", raw, hashlib.sha256).hexdigest()
    assert wallets.verify_webhook(raw, sig) and not wallets.verify_webhook(raw, "0" * 64)
    wallets.handle_webhook(json.loads(raw))
    assert wallets.wallet("tracking-agent")["status"] == "exhausted"
