"""MCP simulation: realistic shopper messages -> the tool calls an assistant would make ->
real MCP calls over HTTP to the running server -> checks on every result.

Starts two servers itself (offline fake Keenable):
  :8000  normal
  :8001  Time Machine disabled (simulates a 403 from Keenable)

Usage:  python tests/simulate.py        (writes tests/simulation_transcript.md)
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from fastmcp import Client

ROOT = Path(__file__).resolve().parents[1]
ALICE, BOB = "tok_alice_7f3k", "tok_bob_9q2m"
LOG: list[str] = []
RESULTS: list[tuple[str, bool]] = []


def say(line=""):
    print(line)
    LOG.append(line)


def unwrap(res):
    if res.is_error:
        return {"tool_error": res.content[0].text if res.content else "error"}
    sc = res.structured_content
    if isinstance(sc, dict) and set(sc) == {"result"}:
        return sc["result"]
    return sc if sc is not None else res.data


def short(obj, n=420):
    s = json.dumps(obj, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + " …"


async def turn(port, user, n, message, calls, check, expect):
    """One conversation turn: the user's message, the tool calls, then a check."""
    say(f"\n### {n}. {('Alice' if user == ALICE else 'Bob' if user == BOB else user)}: \"{message}\"")
    outs = []
    async with Client(f"http://localhost:{port}/mcp?key={user}") as c:
        for name, args in calls:
            try:
                out = unwrap(await c.call_tool(name, args, raise_on_error=False))
            except Exception as e:  # connection-level failure
                out = {"exception": str(e)}
            outs.append(out)
            say(f"- `{name}({', '.join(f'{k}={v!r}' for k, v in args.items())})`")
            say(f"  → {short(out)}")
    try:
        ok = bool(check(outs))
    except Exception as e:
        ok = False
        say(f"  check raised: {e!r}")
    RESULTS.append((f"{n}. {message}", ok))
    say(f"- **Expected:** {expect} → {'PASS' if ok else 'FAIL'}")
    return outs


def send_webhook(port, monitor_id, user, url, old, new, event_id=None):
    secret = "whsec_dGVzdHNlY3JldHRlc3RzZWNyZXQ="  # the fake API's monitor secret
    event_id = event_id or f"evt_{int(time.time() * 1000)}"
    summary = f"Price dropped from {old:g} EUR to {new:g} EUR."
    body = json.dumps({
        "id": event_id, "type": "monitor.page.changed", "metadata": {"user": user},
        "data": {"monitor_id": monitor_id,
                 "run": {"changes": {"changed": True, "summary": summary,
                                     "items": [f"Price {new:g} EUR (was {old:g})"]}},
                 "page": {"url": url, "title": "Veja Campo White", "summary": summary,
                          "items": [f"Price {new:g} EUR (was {old:g})"]}}}).encode()
    ts = str(int(time.time()))
    key = base64.b64decode(secret[6:])
    sig = base64.b64encode(hmac.new(key, f"{event_id}.{ts}.".encode() + body,
                                    hashlib.sha256).digest()).decode()
    return httpx.post(f"http://localhost:{port}/keenable-webhook", content=body, headers={
        "content-type": "application/json", "webhook-id": event_id,
        "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"}).json()


def start_server(port, extra_env):
    env = {**os.environ, "KEENABLE_FAKE": "1", "PORT": str(port),
           "PUBLIC_URL": f"http://localhost:{port}", **extra_env}
    p = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            if httpx.get(f"http://localhost:{port}/health").status_code == 200:
                return p
        except httpx.HTTPError:
            time.sleep(0.2)
    raise RuntimeError(f"server on {port} did not start")


def prices(offers):
    return [(o["store"], o["price"]) for o in offers]


async def main():
    P = 8000
    say("# ShopScout MCP simulation transcript")
    say("Server: offline fake Keenable API. Every call below is a real MCP tool call over HTTP.")

    # ---------------------------------------------------------------- Alice
    say("\n## Shopper 1: Alice (size 38, €120 budget, minimalist)")
    await turn(P, ALICE, 1, "Hi! What do you know about me?",
               [("get_my_profile", {})],
               lambda o: o[0]["name"] == "Alice" and o[0]["budget_eur"] == 120,
               "returns Alice's profile")

    o = await turn(P, ALICE, 2, "Find me white sneakers in my size within my budget.",
                   [("get_my_profile", {}), ("find_offers", {"product": "white sneakers veja", "size": "38"})],
                   lambda o: prices(o[1]) == [("footway.fi", 89.95), ("zalando.fi", 119.0)],
                   "only size-38 offers ≤ €120, cheapest first; forum/video links, the "
                   "€135 pair and the Arket pair (no size 38) are filtered out")

    await turn(P, ALICE, 3, "Zalando says it's down from €150 to €119 for Black Friday. Is that a real deal?",
               [("check_deal", {"url": "https://www.zalando.fi/veja-campo"})],
               lambda o: o[0]["verdict"] == "fake_discount",
               "fake_discount: the shoe has cost about €120 for months; the €150 'was' price is inflated")

    await turn(P, ALICE, 4, "And the Footway one at €89.95?",
               [("check_deal", {"url": "https://www.footway.fi/veja-campo"})],
               lambda o: o[0]["verdict"] == "real_deal" and o[0]["real_savings_vs_median_pct"] > 20,
               "real_deal: lowest price in 6 months, about 25% under its usual price")

    o = await turn(P, ALICE, 5, "Save the Footway pair, and tell me if Zalando drops below €95.",
                   [("add_to_wishlist", {"url": "https://www.footway.fi/veja-campo", "note": "real deal"}),
                    ("track_price", {"url": "https://www.zalando.fi/veja-campo", "target_price": 95})],
                   lambda o: o[0]["saved"] and o[1]["tracking"] and "95" in o[1]["watching_for"],
                   "wishlist saved; page monitor created with a 'below 95' instruction")
    alice_monitor = o[1]["monitor_id"]

    say("\n*(Time passes. Keenable detects the price change and sends a signed webhook.)*")
    r = send_webhook(P, alice_monitor, ALICE, "https://www.zalando.fi/veja-campo", 119, 89,
                     event_id="evt_alice_drop_1")
    say(f"- webhook → {r}")
    r2 = send_webhook(P, alice_monitor, ALICE, "https://www.zalando.fi/veja-campo", 119, 89,
                      event_id="evt_alice_drop_1")
    say(f"- same webhook delivered again (Keenable retry) → {r2}")
    RESULTS.append(("webhook accepted, retry deduplicated", r == {"ok": True} and r2.get("duplicate")))

    await turn(P, ALICE, 6, "Any news on the things I'm tracking?",
               [("get_my_alerts", {}), ("list_my_trackers", {})],
               lambda o: len(o[0]) == 1 and "89" in o[0][0]["summary"] and len(o[1]) == 1,
               "exactly one alert (the retry didn't create a second one) and one tracker")

    await turn(P, ALICE, 7, "I got a bonus, my budget is €150 now. Search again.",
               [("update_my_profile", {"budget_eur": 150}),
                ("find_offers", {"product": "white sneakers veja", "size": "38"})],
               lambda o: o[0]["budget_eur"] == 150 and ("sneakersnstuff.com", 135.0) in prices(o[1]),
               "profile updated; the €135 pair now shows up")

    # ---------------------------------------------------------------- Bob
    say("\n## Shopper 2: Bob (size 44 / L, €300 budget, outdoor gear)")
    await turn(P, BOB, 8, "I need waterproof hiking boots in my size.",
               [("get_my_profile", {}),
                ("find_offers", {"product": "waterproof hiking boots", "size": "44"})],
               lambda o: prices(o[1])[0] == ("xxl.fi", 129.0) and o[1][-1]["in_stock"] is False,
               "same shopping tool, Bob's own size and budget; in-stock offers first, "
               "the out-of-stock one last")

    await turn(P, BOB, 9, "XXL has them at €129, down from €189. Legit?",
               [("check_deal", {"url": "https://www.xxl.fi/salomon-x-ultra-4-gtx"})],
               lambda o: o[0]["verdict"] == "real_deal",
               "real_deal: €189 really was the usual price")

    await turn(P, BOB, 10, "Also a rain shell jacket within my budget.",
               [("find_offers", {"product": "rain shell jacket", "size": "L"})],
               lambda o: ("varusteleka.com", 279.0) in prices(o[0])
               and not any(s == "bergfreunde.fi" for s, _ in prices(o[0])),
               "Fjallraven €279 is included; the €420 Arc'teryx is over budget")

    await turn(P, BOB, 11, "Varusteleka says €399 → €279. Real?",
               [("check_deal", {"url": "https://www.varusteleka.com/fjallraven-keb-jacket"})],
               lambda o: o[0]["verdict"] == "fake_discount",
               "fake_discount: it has sold for about €279 all along")

    o = await turn(P, BOB, 12, "Ping me when Partioaitta has the boots back in my size.",
                   [("track_price", {"url": "https://www.partioaitta.fi/salomon-x-ultra-4-gtx",
                                     "back_in_stock": True})],
                   lambda o: o[0]["tracking"] and "size 44" in o[0]["watching_for"],
                   "back-in-stock tracker that uses Bob's size from his profile")

    await turn(P, BOB, 13, "Any alerts for me?",
               [("get_my_alerts", {}), ("get_my_wishlist", {})],
               lambda o: o[0] == [] and o[1] == [],
               "empty: Bob never sees Alice's alerts or wishlist")

    await turn(P, BOB, 14, f"Stop tracking {alice_monitor}.",
               [("stop_tracking", {"monitor_id": alice_monitor})],
               lambda o: "Not your tracker" in o[0].get("error", ""),
               "refused: Bob can't stop Alice's tracker")

    # ---------------------------------------------------------------- edge cases
    say("\n## Edge cases")
    await turn(P, "tok_stranger", 15, "Show my profile (unknown connector key)",
               [("get_my_profile", {})],
               lambda o: "Unknown shopper" in o[0].get("tool_error", ""),
               "clear error asking for the personal URL")

    await turn(P, ALICE, 16, "Price history for this brand-new shop?",
               [("price_history", {"url": "https://www.newshop.fi/brand-new-item"})],
               lambda o: o[0]["points"] == [] and "No archived" in o[0]["note"],
               "no crash: explains there are no archived copies")

    await turn(P, ALICE, 17, "Find me a flux capacitor.",
               [("find_offers", {"product": "flux capacitor"})],
               lambda o: o[0] == [],
               "empty list, no crash")

    await turn(P, ALICE, 18, "I'm done with the Zalando alert, stop tracking it.",
               [("stop_tracking", {"monitor_id": alice_monitor}), ("list_my_trackers", {})],
               lambda o: o[0] == {"stopped": alice_monitor} and o[1] == [],
               "monitor deleted at Keenable and locally")

    bad = httpx.post(f"http://localhost:{P}/keenable-webhook", headers={
        "webhook-id": "x", "webhook-timestamp": str(int(time.time())), "webhook-signature": "v1,AAAA"},
        json={"id": "x", "type": "monitor.page.changed", "data": {"monitor_id": "mon_fake001"}})
    say(f"\n- forged webhook (bad signature) → {bad.status_code} {bad.json()}")
    RESULTS.append(("forged webhook rejected", bad.status_code == 401))

    say("\n## Keenable account without Time Machine (server on :8001)")
    await turn(8001, ALICE, 19, "Is the Zalando deal real?",
               [("check_deal", {"url": "https://www.zalando.fi/veja-campo"})],
               lambda o: o[0]["verdict"] == "unknown" and "not enabled" in o[0]["reason"],
               "graceful 'unknown' with the reason instead of a crash")

    passed = sum(ok for _, ok in RESULTS)
    say(f"\n## Result: {passed}/{len(RESULTS)} checks passed")
    for name, ok in RESULTS:
        if not ok:
            say(f"- FAILED: {name}")
    (ROOT / "tests" / "simulation_transcript.md").write_text("\n".join(LOG) + "\n")
    return passed == len(RESULTS)


if __name__ == "__main__":
    db = ROOT / "shopscout.db"
    db.unlink(missing_ok=True)
    servers = [start_server(8000, {})]
    try:
        # second server shares the DB; it only needs to differ in Time Machine access
        servers.append(start_server(8001, {"KEENABLE_FAKE_NO_TM": "1"}))
        ok = asyncio.run(main())
    finally:
        for s in servers:
            s.terminate()
        db.unlink(missing_ok=True)
    sys.exit(0 if ok else 1)
