"""Web-door test: the UI's REST API + chat agent, against a running offline server.

Usage: python tests/test_api.py   (starts its own server on :8010 with KEENABLE_FAKE=1)
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://localhost:8010"
ALICE, BOB = "tok_alice_7f3k", "tok_bob_9q2m"
results = []


def call(method, path, user=ALICE, body=None):
    r = httpx.request(method, BASE + path, json=body, headers={"X-User-Key": user}, timeout=30)
    return r.status_code, r.json()


def check(name, ok, detail=""):
    ok = bool(ok)
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def chat(msg, user=ALICE):
    code, out = call("POST", "/api/chat", user, {"message": msg})
    tools = [a["tool"] for a in out.get("actions", [])]
    print(f"\n  {user[4:9]}> {msg}\n  bot> {out.get('reply')}\n       tools: {tools}")
    return out


def main():
    code, page = None, httpx.get(BASE + "/")
    check("UI page served", page.status_code == 200 and "ShopScout" in page.text)
    code, me = call("GET", "/api/me")
    check("profile + MCP link", me["name"] == "Alice" and me["mcp_url"].endswith("/mcp?key=" + ALICE))
    call("POST", "/api/chat/reset", ALICE, {})

    print("\n--- Chat conversation (web door, demo agent) ---")
    o = chat("I need a jacket")
    check("vague request -> clarifying question, no tool yet",
          not o["actions"] and "?" in o["reply"])
    o = chat("For the city, warm and recycled please, max 200")
    proj = o["actions"][0]["result"] if o["actions"] else {}
    check("answer -> create_project with qualities and budget",
          o["actions"] and o["actions"][0]["tool"] == "create_project"
          and proj["constraints"]["qualities"] == ["recycled", "warm"]
          and proj["constraints"]["max_price"] == 200, proj.get("goal"))
    names = [c["product_name"] for c in proj.get("candidates", [])]
    check("ranked candidates, top pick explained",
          names and proj["top_pick"]["reasons"], " > ".join(names[:3]))
    o = chat("Is the Rains one at Zalando a real deal?")
    check("deal check resolves 'Zalando' from the project", o["actions"]
          and o["actions"][0]["tool"] == "check_deal"
          and "rains" in o["actions"][0]["args"]["url"], o["reply"])
    o = chat("Track the COS jacket at Boozt and tell me if it drops below 120")
    check("track via chat", o["actions"] and o["actions"][0]["result"].get("tracking"),
          o["actions"][0]["result"].get("watching_for") if o["actions"] else "")
    o = chat("Find white sneakers veja")
    check("specific product -> find_offers in size 38",
          o["actions"] and all("38" in x["sizes_available"] for x in o["actions"][0]["result"]))

    print("\n--- Projects API (what the Projects screen uses) ---")
    code, plist = call("GET", "/api/projects")
    check("project list", code == 200 and len(plist) == 1 and plist[0]["candidates"] >= 3)
    pid = plist[0]["id"]
    code, p = call("GET", f"/api/projects/{pid}")
    check("project detail grouped by store", p["stores"] >= 3)
    code, p2 = call("POST", f"/api/projects/{pid}/refresh", body={})
    check("refresh project", code == 200 and len(p2["candidates"]) == len(p["candidates"]))
    code, _ = call("GET", f"/api/projects/{pid}", user=BOB)
    check("Bob can't open Alice's project", code == 404)
    code, bp = call("POST", "/api/projects", BOB, {"goal": "hiking boots waterproof", "max_price": 250})
    check("Bob's own project uses his size 44",
          bp["constraints"]["size"] == "44" and bp["candidates"], bp["top_pick"]["product_name"])

    print("\n--- Alerts (demo price drop) ---")
    code, n0 = call("GET", "/api/alerts/count")
    code, drop = call("POST", "/api/demo/price-drop", body={})
    code, n1 = call("GET", "/api/alerts/count")
    check("simulated drop -> unread badge +1", n1["new"] == n0["new"] + 1, drop.get("summary"))
    o = chat("Any alerts?")
    check("chat reports the alert", "1 alert" in o["reply"])
    code, n2 = call("GET", "/api/alerts/count")
    check("reading alerts clears badge", n2["new"] == 0)
    code, bob_alerts = call("GET", "/api/alerts", BOB)
    check("Bob sees none of Alice's alerts", bob_alerts == [])

    print("\n--- Same core through the MCP door ---")
    import asyncio
    from fastmcp import Client

    async def via_mcp():
        async with Client(f"{BASE}/mcp?key={ALICE}") as c:
            ps = (await c.call_tool("list_my_projects", {})).structured_content["result"]
            got = (await c.call_tool("get_project", {"project_id": ps[0]["id"]})).structured_content
            return ps, got
    ps, got = asyncio.run(via_mcp())
    check("MCP sees the project made in the web chat",
          ps[0]["goal"] == p["goal"] and got["candidates"][0]["url"] == p2["candidates"][0]["url"])

    print("\n--- Safety ---")
    code, err = call("GET", "/api/me", user="nobody")
    check("unknown key rejected", code == 403)
    code, err = call("POST", "/api/projects", ALICE, {})
    check("bad request handled", code == 400)

    print(f"\n{sum(results)}/{len(results)} checks passed")
    return all(results)


if __name__ == "__main__":
    (ROOT / "shopscout.db").unlink(missing_ok=True)
    env = {**os.environ, "KEENABLE_FAKE": "1", "PORT": "8010", "PUBLIC_URL": BASE,
           "SCHEDULER": "1", "ANTHROPIC_API_KEY": ""}
    srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=open("/tmp/api_server.log", "w"))
    try:
        for _ in range(50):
            try:
                if httpx.get(BASE + "/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        ok = main()
    finally:
        srv.terminate()
    sys.exit(0 if ok else 1)
