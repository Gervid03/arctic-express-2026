"""One agent turn (spec §6.1): build the context fresh, run the tool loop, finish with respond().

The loop is the Anthropic SDK's tool runner over our own tools, which read and write the same database.
"""
from __future__ import annotations

import json
import threading
import traceback
from typing import Any

import anthropic
from anthropic import beta_tool

from .. import config, research, services
from ..db import all_, dumps, ex, now, one, tx
from ..keenable import KeenableError, client as keenable
from .prompt import SYSTEM

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


class TurnBusy(Exception):
    pass


def _lock(project_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(project_id, threading.Lock())


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)[:20000]


def _eur(c: int | None) -> str:
    return "?" if c is None else f"€{c/100:.2f}"


def build_context(project_id: int, trigger: str, new_message: str | None, event: dict | None) -> str:
    p = services.project_detail(project_id)
    cands = services.candidates(project_id)
    rows = []
    for c in cands:
        b = c["best_offer"] or {}
        rows.append(f"#{c['product_id']} [{c['status']}] {c['name']}"
                    f"{' (' + c['variant'] + ')' if c['variant'] else ''} | {json.dumps(c['attributes'], ensure_ascii=False)}"
                    f" | best {_eur(b.get('price_cents'))} at {b.get('shop', '?')} (offer #{b.get('offer_id')}, trend {b.get('trend')}"
                    f"{', FAKE SALE' if b.get('fake_sale') else ''}) | {c['offer_count']} offers")
    unseen = services.unseen_notes(project_id)
    msgs = services.messages(project_id, limit=20)
    if new_message and msgs and msgs[-1]["role"] == "user":
        msgs = msgs[:-1]  # the new message is shown separately below
    replies = (one("SELECT COUNT(*) AS n FROM messages WHERE project_id=? AND role='agent' AND channel!='system'",
                   project_id) or {"n": 0})["n"]
    parts = [
        f"# Project #{project_id}: {p['title']} (status {p['status']})",
        f"This turn is your reply number {replies + 1} in this project"
        + (" — saved candidates are due now (comparison bases if it is still vague)." if replies >= 2 and not cands else "."),
        f"## Brief\n{p['brief'] or '(none yet)'}",
        "## Constraints (hard limits the person stated)\n" + ("\n".join(
            f"- [{c['id']}] {c['kind']}: {json.dumps(c['value'], ensure_ascii=False)}" for c in p["constraints"]) or "(none)"),
        "## Hypotheses (your reading; not filters)\n" + ("\n".join(
            f"- [{h['id']}] {h['statement']} (confidence {h['confidence']:.2f}, {h['status']}"
            f"{', asked' if h['asked_at'] else ''})" for h in p["hypotheses"]) or "(none)"),
        "## Axes\n" + ("\n".join(f"- {a['name']}: {a['values']} [{a['state']}] {a['note']}" for a in p["axes"]) or "(none set yet)"),
        "## Candidates\n" + ("\n".join(rows) or "(none yet)"),
        "## New notes since your last turn\n" + ("\n".join(
            f"- note {n['id']} on #{n['product_id']}: \"{n['text']}\" (when written: {json.dumps(n['snapshot'], ensure_ascii=False)})"
            for n in unseen) or "(none)"),
        "## Recent chat\n" + ("\n".join(f"{m['role']} ({m['channel']}): {m['content']}" for m in msgs) or "(none)"),
    ]
    if trigger == "event" and event:
        parts.append(f"## EVENT (this turn's trigger)\n{json.dumps(event, ensure_ascii=False, default=str)}")
    elif new_message:
        parts.append(f"## The person's new message\n{new_message}")
    return "\n\n".join(parts)


class Turn:
    """Tools bound to one project and one turn."""

    def __init__(self, project_id: int, turn_id: int):
        self.project_id = project_id
        self.turn_id = turn_id
        self.response: dict[str, Any] | None = None
        self.changes: list[dict] = []
        self.notes_added: list[dict] = []
        self.found: dict[str, dict] = {}  # find_candidates results, by ref
        self.log: list[dict] = []
        self.round = (one("SELECT COALESCE(MAX(round),0)+1 AS r FROM products WHERE project_id=?", project_id) or {"r": 1})["r"]

    def _rec(self, name: str, args: dict, result: Any) -> str:
        self.log.append({"tool": name, "args": args, "ok": not (isinstance(result, dict) and "error" in result)})
        return _j(result)

    def _own_product(self, pid: int) -> None:
        if services.product_project(pid) != self.project_id:
            raise services.NotFound(f"product #{pid} is not in this project")

    def _own_offer(self, oid: int) -> None:
        if services.offer_project(oid) != self.project_id:
            raise services.NotFound(f"offer #{oid} is not in this project")

    def tools(self) -> list:
        t = self

        def safe(name: str, args: dict, fn):
            try:
                return t._rec(name, args, fn())
            except (KeenableError, services.NotFound, ValueError, KeyError) as e:
                return t._rec(name, args, {"error": str(e)})

        @beta_tool
        def get_project_state() -> str:
            """Refresh the project's brief, constraints, hypotheses, axes, candidate table and unseen notes after changes."""
            return safe("get_project_state", {}, lambda: build_context(t.project_id, "chat", None, None))

        @beta_tool
        def get_product(product_id: int) -> str:
            """One product with all its offers, their price points, and its notes.

            Args:
                product_id: The product id (the number in #54).
            """
            def run():
                t._own_product(product_id)
                return services.product_detail(product_id)
            return safe("get_product", {"product_id": product_id}, run)

        @beta_tool
        def set_axes(axes: list[dict[str, Any]]) -> str:
            """Create or update the axes along which this category varies.

            Args:
                axes: List of {"name": "warmth", "values": ["light","mid","arctic"], "state": "open"|"leaning"|"settled", "note": "what is known"}.
            """
            def run():
                with tx() as c:
                    for a in axes:
                        c.execute("""INSERT INTO axes(project_id, name, values_json, state, note, updated_at) VALUES (?,?,?,?,?,?)
                                     ON CONFLICT(project_id, name) DO UPDATE SET values_json=excluded.values_json,
                                     state=excluded.state, note=excluded.note, updated_at=excluded.updated_at""",
                                  (t.project_id, a["name"], dumps(a.get("values") or []), a.get("state") or "open",
                                   a.get("note") or "", now()))
                return {"ok": True, "axes": [a["name"] for a in axes]}
            return safe("set_axes", {"axes": axes}, run)

        @beta_tool
        def scan(query: str, n: int = 10) -> str:
            """Fast look at what exists: a web search only, no product pages read, nothing saved (a second or two).
            Returns title, url, shop, the price if the search snippet shows one, and a snippet. Use it to map the space
            and give the person examples while the request is still broad; several scans per turn are fine.

            Args:
                query: A shopping search query.
                n: How many results (max 20).
            """
            return safe("scan", {"query": query}, lambda: research.scan(query, n=min(max(n, 1), 20)))

        @beta_tool
        def find_candidates(query: str, n: int = 8) -> str:
            """Search the web for products and read each product page (price, was price, 30-day lowest, sizes, image).
            Returns UNSAVED candidates with a ref; save the ones you choose with add_candidates. One query per region of
            the space you want covered, e.g. "women's long down parka arctic warm Finland shop".

            Args:
                query: A shopping search query.
                n: How many candidates to return (max 12).
            """
            def run():
                res = research.find_candidates(query, n=min(max(n, 1), 12))
                out = []
                for c in res:
                    ref = f"c{len(t.found) + 1}"
                    t.found[ref] = c
                    out.append({"ref": ref, **{k: c[k] for k in ("name", "brand", "model", "variant", "shop", "price_cents",
                                                                 "was_price_cents", "lowest_30d_cents", "in_stock", "url")}})
                return out
            return safe("find_candidates", {"query": query, "n": n}, run)

        @beta_tool
        def add_candidates(items: list[dict[str, Any]]) -> str:
            """Save chosen candidates. Each item: {"ref": "c3" (from find_candidates), "reason": "one line why",
            "attributes": {"warmth": "arctic", ...} (one value per axis)}; you may override name/brand/model/variant.
            Without a ref, give url, name and price_cents yourself.

            Args:
                items: The candidates to save.
            """
            def run():
                saved = []
                for it in items:
                    base = dict(t.found.get(it.get("ref") or "", {}))
                    base.update({k: v for k, v in it.items() if k != "ref" and v is not None})
                    if not base.get("url") or not base.get("name"):
                        saved.append({"error": f"item {it.get('ref') or it.get('name')}: needs a ref or url+name"})
                        continue
                    attrs = dict(t.found.get(it.get("ref") or "", {}).get("attributes") or {})
                    attrs.update(it.get("attributes") or {})
                    base["attributes"] = attrs
                    pid = services.add_product(t.project_id, base, t.round, t.turn_id)
                    t.changes.append({"product_id": pid, "change": "added", "reason": base.get("reason") or ""})
                    saved.append({"product_id": pid, "name": base["name"]})
                return saved
            return safe("add_candidates", {"n": len(items)}, run)

        @beta_tool
        def inspect_offer(offer_id: int) -> str:
            """Live read of one offer's page; updates its price, was price, 30-day lowest, sizes and stock.

            Args:
                offer_id: The offer id.
            """
            def run():
                t._own_offer(offer_id)
                return research.inspect_offer(offer_id)
            return safe("inspect_offer", {"offer_id": offer_id}, run)

        @beta_tool
        def find_offers(product_id: int, save: bool = True) -> str:
            """Find the same model at other shops and (by default) save them as offers of this product.

            Args:
                product_id: The product id.
                save: Save the matches as offers (default true).
            """
            def run():
                t._own_product(product_id)
                found = research.find_offers(product_id)
                if save:
                    for c in found:
                        c["offer_id"] = services.add_offer(product_id, c)
                return found
            return safe("find_offers", {"product_id": product_id}, run)

        @beta_tool
        def price_history(offer_id: int) -> str:
            """Read an offer's price history from Keenable's Time Machine (past captures of the page), store it, and get a
            verdict: real_drop, fake_sale, flat or too_little_data. Use before calling anything a deal.

            Args:
                offer_id: The offer id.
            """
            def run():
                t._own_offer(offer_id)
                return research.price_history(offer_id)
            return safe("price_history", {"offer_id": offer_id}, run)

        @beta_tool
        def promote(product_id: int, reason: str) -> str:
            """Shortlist a product the person likes: find its other offers, read their history, watch the cheapest.

            Args:
                product_id: The product id.
                reason: One line why.
            """
            def run():
                t._own_product(product_id)
                services.set_status(t.project_id, [product_id], "shortlisted", reason)
                t.changes.append({"product_id": product_id, "change": "shortlisted", "reason": reason})
                for c in research.find_offers(product_id):
                    services.add_offer(product_id, c)
                detail = services.product_detail(product_id)
                from concurrent.futures import ThreadPoolExecutor
                offers = detail["offers"][:4]
                with ThreadPoolExecutor(max_workers=4) as pool:  # each offer's history in parallel
                    hs = list(pool.map(lambda o: research.price_history(o["offer_id"], max_captures=4), offers))
                verdicts = [{"offer_id": o["offer_id"], "shop": o["shop"], "verdict": h["verdict"], "reason": h["reason"]}
                            for o, h in zip(offers, hs)]
                priced = [o for o in services.product_detail(product_id)["offers"] if o["price_cents"]]
                watched = None
                if priced:
                    best = min(priced, key=lambda o: o["price_cents"])
                    try:
                        watched = research.watch(best["offer_id"])
                    except KeenableError as e:
                        watched = {"error": str(e)}
                _ensure_recheck_job(t.project_id)
                return {"product_id": product_id, "offers": len(detail["offers"]), "verdicts": verdicts, "watch": watched}
            return safe("promote", {"product_id": product_id}, run)

        @beta_tool
        def watch(offer_id: int) -> str:
            """Watch one offer with a Keenable page monitor (price, sizes, stock). At most 5 per project.

            Args:
                offer_id: The offer id.
            """
            def run():
                t._own_offer(offer_id)
                return research.watch(offer_id)
            return safe("watch", {"offer_id": offer_id}, run)

        @beta_tool
        def unwatch(offer_id: int) -> str:
            """Stop watching an offer (frees a monitor slot).

            Args:
                offer_id: The offer id.
            """
            def run():
                t._own_offer(offer_id)
                return research.unwatch(offer_id)
            return safe("unwatch", {"offer_id": offer_id}, run)

        @beta_tool
        def eliminate(product_ids: list[int], reason: str) -> str:
            """Eliminate candidates, with the reason in the person's terms.

            Args:
                product_ids: Product ids.
                reason: One line why.
            """
            def run():
                done = services.set_status(t.project_id, product_ids, "eliminated", reason)
                t.changes += [{"product_id": p, "change": "eliminated", "reason": reason} for p in done]
                return {"eliminated": done}
            return safe("eliminate", {"product_ids": product_ids}, run)

        @beta_tool
        def shortlist(product_ids: list[int], reason: str) -> str:
            """Mark candidates as shortlisted without promoting them.

            Args:
                product_ids: Product ids.
                reason: One line why.
            """
            def run():
                done = services.set_status(t.project_id, product_ids, "shortlisted", reason)
                t.changes += [{"product_id": p, "change": "shortlisted", "reason": reason} for p in done]
                return {"shortlisted": done}
            return safe("shortlist", {"product_ids": product_ids}, run)

        @beta_tool
        def upsert_hypothesis(statement: str, confidence: float, evidence: dict[str, Any], status: str = "open",
                              hypothesis_id: int | None = None, asked: bool = False) -> str:
            """Create or update a hypothesis about what the person wants. Not a filter.

            Args:
                statement: E.g. "prefers dark colours".
                confidence: 0 to 1.
                evidence: {"notes": [ids], "messages": [ids], "products": [ids], "why": "short"}.
                status: open, confirmed, rejected or dropped.
                hypothesis_id: Give it to update an existing one.
                asked: True when your reply asks the person about it.
            """
            def run():
                t_ = now()
                if hypothesis_id:
                    with tx() as c:
                        cur = c.execute("""UPDATE hypotheses SET statement=?, confidence=?, evidence_json=?, status=?,
                                           asked_at=COALESCE(asked_at, ?), updated_at=? WHERE id=? AND project_id=?""",
                                        (statement, confidence, dumps(evidence), status, t_ if asked else None, t_,
                                         hypothesis_id, t.project_id))
                        if not cur.rowcount:
                            raise services.NotFound(f"hypothesis {hypothesis_id}")
                    return {"hypothesis_id": hypothesis_id}
                hid = ex("""INSERT INTO hypotheses(project_id, statement, confidence, status, evidence_json, asked_at,
                            created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)""",
                         t.project_id, statement, confidence, status, dumps(evidence), t_ if asked else None, t_, t_)
                return {"hypothesis_id": hid}
            return safe("upsert_hypothesis", {"statement": statement}, run)

        @beta_tool
        def set_constraint(kind: str, value: Any, source_message_id: int | None = None) -> str:
            """Record a hard limit the person stated outright. kind: size, max_price (value in cents), ship_to, gender, other.

            Args:
                kind: size, max_price, ship_to, gender or other.
                value: The value; max_price in integer cents.
                source_message_id: The message where they said it.
            """
            def run():
                ex("UPDATE constraints SET active=0 WHERE project_id=? AND kind=? AND kind!='other'", t.project_id, kind)
                cid = ex("""INSERT INTO constraints(project_id, kind, value_json, source_message_id, created_at)
                            VALUES (?,?,?,?,?)""", t.project_id, kind, dumps(value), source_message_id, now())
                return {"constraint_id": cid}
            return safe("set_constraint", {"kind": kind}, run)

        @beta_tool
        def drop_constraint(constraint_id: int) -> str:
            """Deactivate a constraint the person withdrew.

            Args:
                constraint_id: The constraint id.
            """
            return safe("drop_constraint", {"id": constraint_id}, lambda: {
                "dropped": bool(ex("UPDATE constraints SET active=0 WHERE id=? AND project_id=?", constraint_id, t.project_id) or True)})

        @beta_tool
        def add_note(product_id: int, text: str) -> str:
            """Attach a note of yours to one candidate: how it sits against their preferences and what it tests
            ("Fits: wool, under €40. Tests: is ankle length fine?"), or a question ("This is your only long coat. Is
            the length why it survived?").

            Args:
                product_id: The product id.
                text: The note or question.
            """
            def run():
                n = services.add_note(t.project_id, product_id, "agent", text)
                t.notes_added.append({"note_id": n["id"], "product_id": product_id})
                return {"note_id": n["id"]}
            return safe("add_note", {"product_id": product_id}, run)

        @beta_tool
        def update_brief(text: str, category: str | None = None, title: str | None = None) -> str:
            """Replace the project's one-paragraph summary of what the person seems to want.

            Args:
                text: The new brief.
                category: The product category as one lowercase singular noun ("jacket", "socks", "ram", "laptop"), once known.
                title: The project's name in their list, 2-5 plain words ("Comfortable train headphones"). Give one
                    on your first turn, and again when the search changes what it is about.
            """
            def run():
                name = " ".join((title or "").split())[:60] or None
                ex("UPDATE projects SET brief=?, category=COALESCE(?, category), title=COALESCE(?, title), updated_at=? "
                   "WHERE id=?", text, category.strip().lower() if category else None, name, now(), t.project_id)
                return {"ok": True}
            return safe("update_brief", {}, run)

        @beta_tool
        def notify(kind: str, text: str, offer_id: int | None = None) -> str:
            """Tell the person something without being asked (event turns): kind deal, restock, under_limit or info.

            Args:
                kind: deal, restock, under_limit or info.
                text: What changed, compared to what, and why it is real.
                offer_id: The offer it is about.
            """
            return safe("notify", {"kind": kind}, lambda: {"feed_id": services.add_feed(t.project_id, kind, text, offer_id)})

        @beta_tool
        def schedule(kind: str, every_minutes: int, payload: dict[str, Any] | None = None) -> str:
            """Schedule recurring work: recheck_offers (re-read prices of unwatched offers) or find_offers (look for the
            same product at new shops; payload {"product_id": n}).

            Args:
                kind: recheck_offers or find_offers.
                every_minutes: Interval, at least 60.
                payload: Job details.
            """
            def run():
                if kind not in ("recheck_offers", "find_offers"):
                    raise ValueError("kind must be recheck_offers or find_offers")
                jid = ex("""INSERT INTO jobs(project_id, kind, payload_json, every_minutes, next_run_at, enabled)
                            VALUES (?,?,?,?,?,1)""", t.project_id, kind, dumps(payload or {}), max(60, every_minutes), now())
                return {"job_id": jid}
            return safe("schedule", {"kind": kind}, run)

        @beta_tool
        def unschedule(job_id: int) -> str:
            """Disable a scheduled job.

            Args:
                job_id: The job id.
            """
            return safe("unschedule", {"job_id": job_id}, lambda: {
                "ok": bool(ex("UPDATE jobs SET enabled=0 WHERE id=? AND project_id=?", job_id, t.project_id) or True)})

        @beta_tool
        def respond(message: str, questions: list[dict[str, Any]] | None = None,
                    examples: list[dict[str, Any]] | None = None) -> str:
            """Finish the turn: the reply the person (or their agent) reads. Call exactly once, last.

            Args:
                message: Short prose: what changed and why.
                questions: Up to two: {"kind": "decide", "text": "...", "axis": "warmth"} and/or {"kind": "check", "text": "...", "hypothesis_id": 31}.
                examples: While nothing is saved as a candidate yet: up to 8 links from your scans that show the kinds you describe, each {"title": "...", "url": "...", "price": "€29" or null, "kind": "which option it illustrates"}.
            """
            t.response = {"message": message, "questions": (questions or [])[:2], "examples": (examples or [])[:8]}
            return t._rec("respond", {}, {"ok": True, "note": "Turn complete. Stop here."})

        # raw Keenable fallback (§8.2): nothing is written to the database
        @beta_tool
        def keenable_search(query: str, max_results: int = 10) -> str:
            """Raw Keenable web search (fallback). Returns title, url, snippet.

            Args:
                query: Search query; supports "exact phrase", site:shop.fi, -site:x.com.
                max_results: 1 to 50.
            """
            return safe("keenable_search", {"query": query}, lambda: keenable().search(query, max_results=max_results))

        @beta_tool
        def keenable_fetch(urls: list[str], prompt: str | None = None) -> str:
            """Raw Keenable page fetch (fallback); with a prompt the content becomes the answer to it.

            Args:
                urls: Up to 10 URLs.
                prompt: Optional extraction prompt; ask for JSON.
            """
            return safe("keenable_fetch", {"urls": urls}, lambda: [
                {k: p.get(k) for k in ("url", "title", "content", "error")} for p in keenable().fetch(urls[:10], prompt=prompt)])

        @beta_tool
        def keenable_tm_fetch(urls: list[str], as_of: str) -> str:
            """Raw Time Machine fetch: pages as they were at as_of (RFC 3339 with a zone, e.g. 2026-06-01T00:00:00Z).

            Args:
                urls: Up to 10 URLs.
                as_of: RFC 3339 timestamp with a time zone.
            """
            return safe("keenable_tm_fetch", {"urls": urls}, lambda: [
                {k: p.get(k) for k in ("url", "status", "content", "error")} for p in keenable().tm_fetch(urls, as_of)])

        @beta_tool
        def keenable_tm_versions(url: str) -> str:
            """Raw Time Machine: when Keenable captured one page, newest first.

            Args:
                url: The page URL.
            """
            return safe("keenable_tm_versions", {"url": url}, lambda: keenable().tm_versions(url))

        return [get_project_state, get_product, set_axes, scan, find_candidates, add_candidates, inspect_offer, find_offers,
                price_history, promote, watch, unwatch, eliminate, shortlist, upsert_hypothesis, set_constraint,
                drop_constraint, add_note, update_brief, notify, schedule, unschedule, respond,
                keenable_search, keenable_fetch, keenable_tm_fetch, keenable_tm_versions]


def _ensure_recheck_job(project_id: int) -> None:
    if not one("SELECT id FROM jobs WHERE project_id=? AND kind='recheck_offers' AND enabled=1", project_id):
        ex("""INSERT INTO jobs(project_id, kind, payload_json, every_minutes, next_run_at, enabled)
              VALUES (?, 'recheck_offers', '{}', 1440, ?, 1)""", project_id, now())


_anthropic: anthropic.Anthropic | None = None


def _client() -> anthropic.Anthropic:
    global _anthropic
    if _anthropic is None:
        _anthropic = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY or None, timeout=config.TURN_TIMEOUT_S)
    return _anthropic


def run_loop(turn: Turn, context: str) -> tuple[int, int]:
    """The model call. Separated so tests can replace it."""
    runner = _client().beta.messages.tool_runner(
        model=config.MODEL,
        max_tokens=16000,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        thinking={"type": "adaptive"},
        output_config={"effort": config.EFFORT},
        betas=["server-side-fallback-2026-07-01"],
        extra_body={"fallbacks": "default"},
        tools=turn.tools(),
        messages=[{"role": "user", "content": context}],
        max_iterations=config.MAX_TOOL_ITERATIONS,
    )
    tin = tout = 0
    last = None
    for msg in runner:
        last = msg
        tin += msg.usage.input_tokens or 0
        tout += msg.usage.output_tokens or 0
        if turn.response is not None and msg.stop_reason != "tool_use":
            break
    if turn.response is None and last is not None:
        text = "".join(getattr(b, "text", "") for b in last.content if getattr(b, "type", "") == "text").strip()
        if last.stop_reason == "refusal":
            text = "I can't help with that request."
        turn.response = {"message": text or "(no reply)", "questions": [], "examples": []}
    return tin, tout


def run_turn(project_id: int, trigger: str, message: str | None = None, channel: str = "ui",
             event: dict | None = None, wait_s: float = 5) -> dict:
    """Run one turn. trigger: chat | event | schedule. Returns the turn response (spec §9)."""
    lock = _lock(project_id)
    if not lock.acquire(timeout=wait_s):
        raise TurnBusy(f"project #{project_id} already has a turn running")
    try:
        msg_id = services.add_message(project_id, "user", channel, message) if message else None
        context = build_context(project_id, trigger, message, event)
        if msg_id:
            context += f"\n\n(message id {msg_id})"
        turn_id = ex("INSERT INTO turns(project_id, trigger, trigger_ref, started_at) VALUES (?,?,?,?)",
                     project_id, trigger, str(msg_id or (event or {}).get("event_id") or ""), now())
        notes_before = [n["id"] for n in services.unseen_notes(project_id)]
        turn = Turn(project_id, turn_id)
        try:
            tin, tout = run_loop(turn, context)
        except Exception as e:  # the turn fails; the person still gets an answer
            traceback.print_exc()
            ex("UPDATE turns SET status='failed', error=?, finished_at=?, tool_log_json=? WHERE id=?",
               f"{type(e).__name__}: {e}", now(), dumps(turn.log), turn_id)
            raise
        resp = {"turn_id": turn_id, "questions": [], "examples": [], **(turn.response or {"message": ""}),
                "candidate_changes": turn.changes, "notes_added": turn.notes_added}
        services.add_message(project_id, "agent", channel if trigger == "chat" else "system", resp["message"], turn_id,
                             meta={"questions": resp["questions"], "examples": resp["examples"]})
        with tx() as c:
            c.executemany("UPDATE notes SET seen_by_turn=? WHERE id=?", [(turn_id, n) for n in notes_before])
            c.execute("""UPDATE turns SET status='done', response_json=?, tool_log_json=?, input_tokens=?, output_tokens=?,
                         finished_at=? WHERE id=?""", (dumps(resp), dumps(turn.log), tin, tout, now(), turn_id))
        services.touch(project_id)
        return resp
    finally:
        lock.release()


def run_event_turn_async(project_id: int, event: dict) -> None:
    def go():
        try:
            run_turn(project_id, "event", event=event, wait_s=config.TURN_TIMEOUT_S)
        except Exception:
            traceback.print_exc()
            services.add_feed(project_id, event.get("kind") or "info", event.get("reason") or "price update",
                              event.get("offer_id"))
    threading.Thread(target=go, daemon=True).start()


def last_turns(project_id: int, n: int = 5) -> list[dict]:
    return all_("SELECT id, trigger, status, input_tokens, output_tokens, started_at, finished_at, error FROM turns "
                "WHERE project_id=? ORDER BY id DESC LIMIT ?", project_id, n)
