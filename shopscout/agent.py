"""The agent behind the web UI chat (front door 1).

- With ANTHROPIC_API_KEY: Claude with tool use, calling the same services.py functions the MCP
  server exposes (front door 2 = the shopper's own AI calling them over MCP).
- Without a key: a small rule-based demo agent, so the prototype works offline.

chat(user, text) -> {"reply": str, "actions": [{"tool", "args", "result"}], "engine": str}
The UI renders each action's result as a card (offers, project, deal check, …).
"""
from __future__ import annotations

import json
import os
import re

import services
import store
from keenable_client import KeenableError

MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")

SYSTEM = """You are ShopScout, a personal shopping assistant for {name}.
Shopper profile: {profile}

How to work:
- The shopper opened this chat with the "New project" button, so the goal is a shopping project.
  If the request is vague (e.g. just "jacket"), ask at most 2 short questions first: what it's for
  and which qualities matter (budget only if not in the profile). Then call create_project.
  Call create_project only once per chat; after that, help within that project.
- Use find_offers for quick lookups of a specific product. Before calling anything a good deal, use check_deal.
- Say "no real saving" (not "fake") when the old price was never really charged.
- Offer track_price when the shopper would rather wait.
- Keep replies short: 1-3 sentences. The UI shows cards for tool results, so don't list every
  offer again; give the recommendation and why."""

# ------------------------------------------------------------------ tools
TOOLS = [
    {"name": "find_offers", "description": "Live offers for a specific product across stores, "
     "filtered by the shopper's size and budget.",
     "input_schema": {"type": "object", "properties": {
         "product": {"type": "string"}, "max_price": {"type": "number"},
         "size": {"type": "string"}}, "required": ["product"]}},
    {"name": "create_project", "description": "Start a shopping project (e.g. 'winter jacket') "
     "after clarifying. Searches stores, checks price history and ranks candidates.",
     "input_schema": {"type": "object", "properties": {
         "goal": {"type": "string"}, "max_price": {"type": "number"},
         "qualities": {"type": "array", "items": {"type": "string"}}}, "required": ["goal"]}},
    {"name": "list_projects", "description": "The shopper's projects.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_project", "description": "Ranked candidates of one project.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "integer"}},
                      "required": ["project_id"]}},
    {"name": "check_deal", "description": "Is a product's discount real? Compares the current "
     "price with its archived price history.",
     "input_schema": {"type": "object", "properties": {"url": {"type": "string"}},
                      "required": ["url"]}},
    {"name": "track_price", "description": "Watch a product page; alert when below target_price "
     "or back in stock.",
     "input_schema": {"type": "object", "properties": {
         "url": {"type": "string"}, "target_price": {"type": "number"},
         "back_in_stock": {"type": "boolean"}}, "required": ["url"]}},
    {"name": "alerts", "description": "The shopper's price-drop / restock alerts.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "update_profile", "description": "Save new preferences the shopper mentions.",
     "input_schema": {"type": "object", "properties": {
         "budget_eur": {"type": "number"}, "shoe_size": {"type": "string"},
         "clothing_size": {"type": "string"}, "style": {"type": "string"}}}},
]


def run_tool(user: str, name: str, args: dict):
    fn = {
        "find_offers": lambda a: services.find_offers(user, **a),
        "create_project": lambda a: services.create_project(user, **a),
        "list_projects": lambda a: services.list_projects(user),
        "get_project": lambda a: services.get_project(user, int(a["project_id"])),
        "check_deal": lambda a: services.check_deal(user, a["url"]),
        "track_price": lambda a: services.track_price(user, **a),
        "alerts": lambda a: services.alerts(user),
        "update_profile": lambda a: services.update_profile(user, **a),
    }.get(name)
    if not fn:
        return {"error": f"unknown tool {name}"}
    try:
        return fn(args)
    except KeenableError as e:
        return services.keenable_error(e)
    except services.UserError as e:
        return {"error": str(e)}


# ----------------------------------------------------------- Claude agent
def _claude_chat(user: str, text: str, history: list) -> dict:
    import anthropic

    prof = services.profile(user)
    client = anthropic.Anthropic()
    system = SYSTEM.format(name=prof.get("name", "the shopper"), profile=json.dumps(prof))
    messages = [m for m in history if m.get("role") in ("user", "assistant")][-12:]
    messages = [{"role": m["role"], "content": m["content"]} for m in messages]
    messages.append({"role": "user", "content": text})
    actions = []
    for _ in range(6):
        resp = client.messages.create(model=MODEL, max_tokens=1200, system=system,
                                      tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": [b.model_dump() for b in resp.content]})
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in resp.content:
            if b.type == "tool_use":
                out = run_tool(user, b.name, b.input)
                actions.append({"tool": b.name, "args": b.input, "result": out})
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(out, default=str)[:20000]})
        messages.append({"role": "user", "content": results})
    reply = " ".join(b.text for b in resp.content if b.type == "text").strip()
    return {"reply": reply or "Done.", "actions": actions, "engine": MODEL}


# ------------------------------------------------------- offline demo agent
CATEGORIES = ["jacket", "coat", "parka", "sneakers", "shoes", "boots", "dress", "jeans",
              "sweater", "bag", "backpack", "shirt", "trousers", "hoodie"]
QUALITIES = {"warm": "warm", "waterproof": "waterproof", "rain": "waterproof",
             "recycled": "recycled", "sustainable": "recycled", "eco": "recycled",
             "light": "light", "wool": "wool", "down": "down", "leather": "leather",
             "breathable": "breathable"}
STORE_WORDS = re.compile(r"\b([a-z0-9-]+\.(?:fi|com|se|de))\b|\b(zalando|boozt|arket|footway|"
                         r"hm|h&m|cos|xxl|stockmann|ellos|varusteleka|partioaitta|"
                         r"sneakersnstuff|bergfreunde)\b", re.I)


FILLER = {"i", "need", "want", "a", "an", "some", "new", "find", "me", "show", "get", "look",
          "for", "looking", "please", "can", "you", "help", "buy", "to", "the", "my", "pair", "of",
          "would", "like", "hi", "hey", "help", "with"}


def _new_request(t: str) -> bool:
    """A fresh request (names a product) rather than an answer to our question."""
    return bool(re.match(r"^(find|show|i need|i want|look for|search)\b", t)) and \
        any(c in t for c in CATEGORIES)


def _money(t: str) -> float | None:
    m = re.search(r"(?:€|eur\s*)(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(?:€|eur|euros?)\b"
                  r"|(?:under|below|max|budget(?: of)?)\s*(\d+(?:[.,]\d+)?)", t, re.I)
    if not m:
        return None
    return float(next(g for g in m.groups() if g).replace(",", "."))


def _known_items(user: str) -> list[dict]:
    """Products the shopper has seen recently (projects + last offers), to resolve 'Zalando one'."""
    items = []
    for p in store.list_projects(user)[:3]:
        items += store.get_candidates(p["id"])
    for m in reversed(store.get_chat(user)):
        for a in m.get("actions", []):
            r = a.get("result")
            if isinstance(r, list):
                items += [x for x in r if isinstance(x, dict) and "url" in x]
    return items


def _find_item(user: str, text: str) -> dict | None:
    url = re.search(r"https?://\S+", text)
    if url:
        return {"url": url.group(0).rstrip(".,)")}
    m = STORE_WORDS.search(text)
    words = set(re.findall(r"[a-z]+", text.lower()))
    items = _known_items(user)
    if m:
        name = (m.group(1) or m.group(2)).lower().replace("h&m", "hm")
        items = [i for i in items if name in i["url"].lower()] or items
    # prefer the item whose product name shares words with the message
    items.sort(key=lambda i: -len(words & set((i.get("product_name") or "").lower().split())))
    return items[0] if items and (m or len(items) == 1 or words &
                                  set((items[0].get("product_name") or "").lower().split())) else None


def _demo_chat(user: str, text: str, history: list) -> dict:
    t = text.lower().strip()
    prof = services.profile(user)
    act = lambda tool, args: {"tool": tool, "args": args, "result": run_tool(user, tool, args)}
    last = next((m for m in reversed(history) if m["role"] == "assistant"), {})
    pending = last.get("pending")

    # 2) alerts / news
    if any(w in t for w in ("alert", "news", "update", "anything new")):
        a = act("alerts", {})
        n = len(a["result"]) if isinstance(a["result"], list) else 0
        return {"reply": f"You have {n} alert{'s' if n != 1 else ''}." if n else
                "No alerts yet. I'll let you know when something you track changes.",
                "actions": [a]}

    # 3) projects list
    if "project" in t and any(w in t for w in ("my", "show", "list", "how")):
        a = act("list_projects", {})
        return {"reply": f"You have {len(a['result'])} project(s).", "actions": [a]}

    # 4) track
    if any(w in t for w in ("track", "tell me if", "tell me when", "notify", "ping", "watch")):
        item = _find_item(user, text)
        if not item:
            return {"reply": "Which product should I track? Paste the link or name the store.",
                    "actions": []}
        args = {"url": item["url"]}
        price = _money(t)
        if price:
            args["target_price"] = price
        if "stock" in t or "back" in t:
            args["back_in_stock"] = True
        a = act("track_price", args)
        return {"reply": "Tracking it. I'll alert you " +
                (f"when it drops below €{price:g}." if price else "when it changes."),
                "actions": [a]}

    # 5) deal check
    if any(w in t for w in ("deal", "real", "legit", "worth", "discount", "fake", "sale")):
        item = _find_item(user, text)
        if not item:
            return {"reply": "Which product? Paste the link or mention the store.", "actions": []}
        a = act("check_deal", {"url": item["url"]})
        d = a["result"]
        verdict = services.VERDICT_LABEL.get(d.get("verdict"), "Unknown")
        reason = " ".join(d.get("reasons") or [d.get("reason", "")])
        return {"reply": f"{verdict}. {reason}", "actions": [a]}

    # 6) budget update
    if "budget" in t and _money(t):
        a = act("update_profile", {"budget_eur": _money(t)})
        return {"reply": f"Saved: your budget is now €{_money(t):g}.", "actions": [a]}

    # 7) profile
    if "about me" in t or "my profile" in t or "know about me" in t:
        return {"reply": f"You're {prof['name']}: shoe size {prof.get('shoe_size')}, clothing "
                         f"{prof.get('clothing_size')}, budget €{prof.get('budget_eur')}, you like "
                         f"{', '.join(prof.get('favorite_brands', []))}.", "actions": []}

    # 7b) answer to our clarifying question -> create project
    if pending and not _new_request(t):
        quals = sorted({v for k_, v in QUALITIES.items() if k_ in t})
        goal = pending["goal"]
        for use in ("city", "hiking", "office", "running", "party", "work", "travel"):
            if use in t:
                goal = f"{use} {goal}" if use not in goal else goal
        budget = _money(t) or prof.get("budget_eur")
        a = act("create_project", {"goal": goal, "max_price": budget, "qualities": quals})
        p = a["result"]
        if "error" in p or not p.get("candidates"):
            return {"reply": "I couldn't find matching offers yet. Try loosening the budget or "
                             "qualities.", "actions": [a]}
        top = p["top_pick"]
        return {"reply": f"I started a project \"{p['goal']}\" and ranked {len(p['candidates'])} "
                         f"options from {p['stores']} stores. Top pick: {top['product_name']} at "
                         f"€{top['price']:g} ({top['store']}): {top['label'].lower()}.",
                "actions": [a]}

    # 8) shopping request
    cat = next((c for c in CATEGORIES if c in t or c.rstrip("s") in t), None)
    if cat:
        quals = [v for k_, v in QUALITIES.items() if k_ in t]
        extra = [w for w in re.findall(r"[a-z&]+", t) if w not in FILLER and w.rstrip("s") not in
                 {c.rstrip("s") for c in CATEGORIES}]
        specific = bool(extra or quals or STORE_WORDS.search(t) or _money(t))
        if not specific:  # vague -> clarify (max 2 questions)
            return {"reply": f"Happy to help find a {cat}. Two quick questions: what's it for "
                             f"(city, hiking, office…)? And what matters most: warm, waterproof, "
                             f"recycled materials, light?",
                    "actions": [], "pending": {"goal": cat}}
        product = re.sub(r"^(find|show|get|i need|i want|look for)( me)?( an?| some)?\s+", "", t)
        a = act("find_offers", {"product": product, **({"max_price": _money(t)} if _money(t) else {})})
        offers = a["result"] if isinstance(a["result"], list) else []
        if not offers:
            return {"reply": "No offers in your size and budget yet. Want me to start a project "
                             "and keep looking?", "actions": [a], "pending": {"goal": cat}}
        best = offers[0]
        return {"reply": f"Found {len(offers)} offers in your size and budget. Cheapest in stock: "
                         f"{best.get('product_name')} at €{best['price']:g} on {best['store']}.",
                "actions": [a]}

    return {"reply": "I can find products, start a shopping project, check if a discount is real, "
                     "or track prices. Try: \"I need a jacket\".", "actions": []}


# --------------------------------------------------------------------- entry
def chat(user: str, text: str) -> dict:
    services.profile(user)  # raises UserError for unknown keys
    history = store.get_chat(user)
    if os.getenv("ANTHROPIC_API_KEY") and os.getenv("AGENT_MODE") != "demo":
        out = _claude_chat(user, text, history)
    else:
        out = _demo_chat(user, text, history)
        out["engine"] = "demo agent (offline)"
    history.append({"role": "user", "content": text})
    history.append({"role": "assistant", "content": out["reply"],
                    "actions": out.get("actions", []), "pending": out.get("pending")})
    store.save_chat(user, history)
    return out


def history(user: str) -> list:
    services.profile(user)
    return store.get_chat(user)


def reset(user: str) -> None:
    store.save_chat(user, [])
