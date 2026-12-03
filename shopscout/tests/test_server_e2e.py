"""Run the server with KEENABLE_FAKE=1 first, then: python tests/test_server_e2e.py"""
import asyncio, json, subprocess, sys
from fastmcp import Client

async def main():
    async with Client("http://localhost:8000/mcp?key=tok_alice_7f3k") as c:
        tools = [t.name for t in await c.list_tools()]
        print("tools:", tools)
        call = lambda n, a={}: c.call_tool(n, a)
        prof = (await call("get_my_profile")).data
        print("profile:", prof["name"], prof["budget_eur"])
        offers = (await call("find_offers", {"product": "Veja Campo", "size": "38"})).structured_content
        print("offers:", json.dumps(offers)[:200])
        deal = (await call("check_deal", {"url": "https://www.zalando.fi/veja-campo"})).structured_content
        print("deal:", deal["verdict"])
        t = (await call("track_price", {"url": "https://www.zalando.fi/veja-campo", "target_price": 95})).structured_content
        print("track:", t)
    # signed webhook from the replay script
    out = subprocess.run([sys.executable, "scripts/replay_webhook.py", "--user", "tok_alice_7f3k",
                          "--url", "https://www.zalando.fi/veja-campo", "--old", "119", "--new", "89"],
                         capture_output=True, text=True)
    print("webhook:", out.stdout.strip(), out.stderr[-300:])
    async with Client("http://localhost:8000/mcp?key=tok_alice_7f3k") as c:
        alerts = (await c.call_tool("get_my_alerts", {})).structured_content
        print("alerts:", json.dumps(alerts)[:300])
    async with Client("http://localhost:8000/mcp?key=tok_bob_9q2m") as c:
        bob = (await c.call_tool("get_my_alerts", {})).structured_content
        print("bob alerts (should be empty):", bob)
    try:
        async with Client("http://localhost:8000/mcp?key=wrong") as c:
            await c.call_tool("get_my_profile", {})
    except Exception as e:
        print("bad key rejected:", str(e)[:80])

asyncio.run(main())
