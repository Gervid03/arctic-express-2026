# Backend specification

Status: **draft v1, 3.12 ~14:00**, agreed in chat between Gergely and Claude. Branch: `backend`.
Background: [`architecture.md`](architecture.md) (the team meeting and the sketch), [`keenable.md`](keenable.md).

## 1. The vision in one paragraph
You tell us what you want, as vaguely as you like ("a jacket"). We show a deliberately **varied** set of real
products from real shops, and you react to them in your own words. Our agent reads those reactions as evidence,
not as rules, and narrows the field step by step. It asks what to decide next and checks its guesses with you
("from your eliminations I think you want a warm coat; should I filter for warm ones?"). The products you keep
are tracked across shops. You hear from us only when something significant happens: a real price drop (checked
against history, not the shop's "was" price), your size back in stock, a price under your limit. A person uses
this through the web UI; their own AI agent uses the same service through MCP.

## 2. Principles (the decisions behind everything below)
1. **Feedback is evidence, never a rule.** Users don't know what they want, so their words are not taken
   literally. We record *"they didn't like the blue of #54"* (with #54's attributes as they were then), not
   *"blue is excluded"*. The agent's reading is a separate, revisable layer of **hypotheses** with confidence and
   evidence. Only **hard limits** that the user states outright ("size 44", "under €150", "ships to Finland")
   filter. Everything else changes ranking and what gets searched next.
2. **Wide first, with deliberate variety.** The first round spreads candidates across the **axes** along which
   the category varies (warmth, length, style, price tier, …), so that reactions teach us something.
3. **A candidate is a product; a product has offers.** "Sorel Joan FRWD Cozy, black" is the product; zio.fi at
   €149 and Zalando at €169 are its offers. Prices, history, monitors and deal checks live on **offers**.
4. **The agent runs only when there is something to think about:** a chat message (UI or MCP), or a
   significant event that plain code has detected. Plain reads (candidates, pictures, prices, history) never go
   through the agent.
5. **Notes wait.** A note on a candidate is stored at once but does not wake the agent; the agent reads all new
   notes on its next turn, which starts with the next chat message.
6. **Monitors are scarce** (about 100 active per Keenable org, shared by all users), so only shortlisted offers
   get one. Everything else is re-checked by the scheduler.
7. **Purpose-made tools first, raw Keenable calls as fallback.** The agent mainly uses our tools (which also
   write to the database); it also has the raw Keenable calls so it can still finish a request when a tool fails.
8. **Natural language is the interface.** Replies and questions are prose. Clickable answer chips may come later.
9. **No payments in this branch.** CREEM is Yoojin's part. We leave a `charge(user, action)` hook in front of
   the paid actions (§11) that does nothing for now.

## 3. Stack and hosting
- **Python 3.12, FastAPI + uvicorn**, one process.
- **SQLite** (one file, WAL mode), plain SQL through `sqlite3`. The schema is in §5.
- **The agent loop is ours**, on the Anthropic Python SDK's tool runner (`client.beta.messages.tool_runner` with
  `@beta_tool` functions). It is a short loop per turn, and its tools are our database and our Keenable client in
  the same process. (Anthropic's hosted Managed Agents would also work, but it adds a beta dependency and
  per-session runtime billing, and our tools would have to cross the network back to us. Not worth it today.)
- **Model:** `claude-opus-5-5`, adaptive thinking, `effort: "medium"` to start, paid from the team's Anthropic
  credits. It has the server-side refusal fallback on (`fallbacks: "default"`).
- **Keenable:** HTTP through `httpx` against `api.keenable.ai` with `X-API-Key`. SELECT goes through its MCP
  server.
- **MCP server:** the official `mcp` Python SDK (FastMCP), streamable HTTP, mounted in the same FastAPI app at
  `/mcp`.
- **Scheduler:** APScheduler in the same process. Its jobs are rows in the `jobs` table, so they survive a
  restart.
- **Hosting:** a Verda CPU instance with a public address (Keenable's monitor webhooks must reach us). Secrets
  in `.env` (`ANTHROPIC_API_KEY`, `KEENABLE_API_KEY`, `KEENABLE_WEBHOOK_SECRET`).
- **Layout:** `backend/app/{main.py, db.py, schema.sql, api.py, mcp_server.py, agent/, keenable.py, deals.py,
  scheduler.py}`, `backend/tests/`, `backend/pyproject.toml`.

## 4. Who the user is
- A `users` row with an **API key** (random, stored hashed). The UI sends it as `Authorization: Bearer <key>`.
  An MCP client puts it in its connection URL (`/mcp?key=…`) or the same header.
- No sign-up flow today: `POST /users` (admin) or a seed script creates the demo users.
- Every query is scoped to the caller's projects.

## 5. Data model (SQLite)
Ids are integers, shown to users as `#54`. Times are UTC ISO strings. Money is **integer cents** plus a currency.

| Table | Purpose and key columns |
|---|---|
| `users` | `id, name, api_key_hash, created_at` |
| `projects` | `id, user_id, title, status (active, bought, archived), brief` (the agent's current one-paragraph summary of what the user seems to want), `created_at, updated_at` |
| `messages` | the chat: `id, project_id, role (user, agent), channel (ui, mcp, system), content, turn_id, created_at` |
| `axes` | the ways this category varies: `id, project_id, name` ("warmth"), `values_json` (["light", "mid", "arctic"]), `state` (open, leaning, settled), `note` (what's known), `updated_at` |
| `constraints` | hard limits the user stated outright: `id, project_id, kind` (size, max_price, ship_to, gender, other), `value_json, source_message_id, active, created_at` |
| `hypotheses` | the agent's reading: `id, project_id, statement` ("prefers dark colours"), `confidence` (0–1), `status` (open, confirmed, rejected, dropped), `evidence_json` (note, message and product ids), `asked_at, created_at, updated_at` |
| `products` | candidates: `id, project_id, name, brand, model, variant` (colour etc.), `image_url, attributes_json` (one value per axis plus anything else the agent extracted), `status` (candidate, shortlisted, eliminated, bought), `status_reason, round` (which narrowing round brought it in), `added_by_turn, created_at, updated_at` |
| `offers` | one product at one shop: `id, product_id, shop` (domain), `url, title, price_cents, currency, was_price_cents` (the shop's "was"), `lowest_30d_cents` (the EU 30-day prior price, if shown), `sizes_json, in_stock, status` (active, watched, dropped, unavailable), `monitor_id, last_checked_at, created_at` |
| `price_points` | the history: `id, offer_id, observed_at, price_cents, was_price_cents, in_stock, sizes_json, source` (fetch, monitor, time_machine), `capture_at` (Keenable's `acquired_at` for history) |
| `notes` | the user's words about one candidate, and the agent's questions on one: `id, project_id, product_id, author` (user, agent), `text, snapshot_json` (the product's attributes and best offer when written), `seen_by_turn` (null until a turn has read it), `created_at` |
| `turns` | one agent run: `id, project_id, trigger` (chat, event, schedule), `trigger_ref, status` (running, done, failed), `response_json, tool_log_json, input_tokens, output_tokens, started_at, finished_at, error` |
| `feed` | what we tell the user without being asked: `id, project_id, kind` (deal, restock, under_limit, info), `offer_id, text, created_at, seen_ui_at, seen_mcp_at` |
| `events` | raw incoming signals: `id, source` (keenable_webhook, scheduler), `offer_id, payload_json, significant` (bool), `reason, received_at, processed_at` |
| `jobs` | scheduled work: `id, project_id, kind` (recheck_offers, find_offers, refresh_history), `payload_json, every_minutes, next_run_at, last_run_at, enabled` |

The **snapshot on a note** is what makes principle 1 work. "Didn't like the colour" stays tied to the colour that
#54 actually had, even after #54's attributes are corrected.

## 6. How things happen
### 6.1 A chat turn (UI or MCP)
1. `POST /projects/{id}/chat` (or the MCP `chat` tool) stores the message, takes the project's **turn lock** (one
   turn per project at a time) and starts a turn.
2. The context, built fresh each turn:
   - the system prompt (§7);
   - the project's brief, its constraints, open hypotheses and axes;
   - a compact candidate table (id, name, key attributes, best price, status);
   - the **new notes** since the last turn, with their snapshots;
   - the last ~20 messages;
   - for an event turn, the event.
3. The tool loop runs (§8). The agent writes through the tools: candidates added or eliminated, hypotheses,
   constraints, axes, the brief.
4. The agent finishes by calling `respond(...)` with the reply (§9). The backend stores it as an agent message,
   marks the notes as seen, and returns the turn response.
5. A turn may take 20–90 s (searches and fetches). **v1:** the request waits for it (timeout 180 s).
   **v1.1:** `POST` returns a `turn_id` at once and `GET /turns/{id}/events` streams progress (SSE).

### 6.2 The first, wide round
For "a jacket":
1. The agent picks 4–6 **axes** and their values, and stores them with `set_axes`.
2. It fills a spread of about **12 candidates** across them: one `web_select` query for a table of products with
   shop, price, URL and image, plus `web_search` to fill gaps.
3. Then it replies with what it found, why these, and one or two questions:
   - a **next decision** ("Next you should decide how warm it should be");
   - a **guess to check** (none yet in round 1).

### 6.3 Narrowing
Each turn reads the new notes and messages, then:
- updates hypotheses: confidence up or down, new ones, dropped ones;
- marks a hypothesis as asked once it has asked about it;
- turns a hypothesis into a **constraint** only when the user confirms it in words;
- eliminates candidates with a reason;
- adds candidates where the evidence points, keeping some variety on axes that are still open.

Its questions fold the hypotheses in ("From your eliminations I'm starting to think you want a warm coat. Is that
right, should I filter for warm ones?"). It can also attach a question to one candidate as an agent **note**
("This is your only long coat. Is the length why it survived?").

### 6.4 Promotion
When the user talks about one candidate positively ("I really like this one but it's so expensive", "the colour
of this one, the style of that one"), or it survives the eliminations into the last few, the agent **promotes**
it:
1. `find_offers`: the same model at other shops.
2. `price_history` on each offer.
3. `watch` on the best (at most **5 watched offers per project**).

A product can be shortlisted without every offer being watched.

### 6.5 Tracking and the deal rule (plain code, `deals.py`)
**Sources of new price points:**
- the Keenable monitor webhook on watched offers;
- the scheduler's `recheck_offers` (daily) on the other active offers of shortlisted and candidate products, using
  a live fetch with an extraction prompt.

**A new price point is significant** when:
- the price is ≤ the user's `max_price` constraint and the previous point was above it; or
- the price is ≤ 0.90 × the lowest earlier price in the offer's history; or
- the user's size is back in stock.

**It is never significant** when only the shop's "was" price changed, or when a "sale" is not supported by the
history. That is a **fake sale**: `was_price` well above every price we've seen in the history window, or above
the shop's own `lowest_30d`.

Not significant → store the point and stop. Significant → an **event turn**: the agent gets the event and the
project context, and writes one feed item with `notify` (what dropped, compared to what, why it's real), and
possibly a question.

### 6.6 Notifications
- Everything goes into the project's `feed`.
- The UI shows it (bell, unread count). An MCP client reads it with `get_updates(project_id, since)`.
- Later, optionally: email or a Discord webhook, so a phone buzzes during the demo.

### 6.7 "OK, buy it"
`POST /projects/{id}/buy {offer_id}`:
1. returns the offer's URL (the shop's cart link if the shop has one);
2. marks the product and project as bought;
3. **deletes the project's monitors**, which frees their slots.

No automatic checkout. The exception for CREEM sellers (the agent buys automatically) is deferred.

## 7. The agent's system prompt (the points it must carry)
- You are a shopping research agent working on one **project** for one user. Your job is to help them find what
  they actually want, which they usually don't know yet.
- **Read reactions as evidence, not rules.** Record what they reacted to and how. Form hypotheses with
  confidence. Never turn a hypothesis into a filter until the user confirms it in words.
- **Start wide and varied.** Spread candidates across the axes. Keep some variety on axes that are still open.
- **Ask one or two things per reply:** what to decide next, and the guess you most need checked, phrased
  naturally and grounded in their own reactions.
- **Every candidate you add needs a reason** in one line.
- **Prices are claims until checked.** Use `price_history` before calling something a deal. Say plainly when a
  "sale" isn't one.
- Keep replies short. The candidates panel shows the details; the reply says what changed and why.
- Always finish with `respond`.

## 8. The agent's tools
### 8.1 Purpose-made tools (first choice)
| Tool | What it does |
|---|---|
| `get_project_state()` | the brief, constraints, hypotheses, axes, candidate table, unseen notes (it's also in the context; this refreshes it after changes) |
| `get_product(product_id)` | one product with its offers, price points and notes |
| `find_candidates(query, axes_spread, n)` | runs SELECT, with a fallback to search + fetch, normalises the results into products and offers, and returns them **unsaved** for the agent to choose from |
| `add_candidates(items[{…, reason}])` | saves the chosen products and offers with their round and reason |
| `inspect_offer(url)` | a live fetch with an extraction prompt (price, was price, 30-day lowest, sizes, stock, image); updates the offer and adds a price point |
| `find_offers(product_id)` | the same model at other shops: search on brand + model + variant, fetch, check it's the same item; returns offers for the agent to confirm and save |
| `price_history(offer_id)` | Time Machine `versions` + `fetch` per capture (up to 10 a call) + extraction; stores the points; returns the history and a **verdict**: real drop, fake sale, flat or too little data |
| `promote(product_id)` | `find_offers` + `price_history` + `watch` on the best, within the per-project cap |
| `watch(offer_id)` / `unwatch(offer_id)` | creates or deletes a Keenable page monitor (`watch_for`: price, sizes, stock; `output_schema`: `price_eur, was_price_eur, lowest_30d_eur, sizes_in_stock`; a schedule; our webhook) |
| `eliminate(product_ids, reason)` / `shortlist(product_ids, reason)` | status changes with a reason |
| `set_axes(axes)` | creates or updates the axes and their state |
| `upsert_hypothesis(statement, confidence, evidence, status)` | the reading layer |
| `set_constraint(kind, value, source_message_id)` / `drop_constraint(id)` | only for limits the user stated outright |
| `add_note(product_id, text)` | an agent question attached to a candidate |
| `update_brief(text)` | the project's summary of what the user seems to want |
| `notify(kind, offer_id, text)` | writes a feed item (event turns) |
| `schedule(kind, payload, every_minutes)` / `unschedule(job_id)` | for example, find new offers for this product daily |
| `respond(message, questions[], candidate_changes[])` | ends the turn (§9) |

### 8.2 Raw Keenable (fallback)
These are the plain API calls, with nothing written to the database:
- `keenable_search(query, …)`
- `keenable_fetch(urls, prompt?, max_age_hours?)`
- `keenable_select(sql)`
- `keenable_tm_search(query, as_of)`
- `keenable_tm_fetch(urls, as_of)`
- `keenable_tm_versions(url)`
- `keenable_monitor_create/get/update/delete/trigger/versions`

After using one, the agent saves what it found through `add_candidates` and the other purpose-made tools.

### 8.3 Keenable details we already verified
- Time Machine `as_of` must be RFC 3339 with a time zone. TM `fetch` takes `"urls"` (up to 10), and a page not
  captured by then returns `"status": "not_captured"`. `versions` is a POST with `{"url"}`, newest capture first.
- `fetch` takes `content.prompt`, which turns the page into an answer to the prompt. Ask for JSON and parse it.
  If the result isn't valid JSON, run one cheap repair call to the model.
- Monitors fire by themselves on their own schedule and POST a signed webhook (Standard Webhooks); `trigger` runs
  one at once. A new topic monitor is empty for a while.

## 9. What a turn returns (UI and MCP alike)
```json
{
  "turn_id": 812,
  "message": "Here are 12 jackets across warmth and length…",
  "questions": [
    {"kind": "decide", "text": "Next you should decide how warm it needs to be: city winter or Lapland?", "axis": "warmth"},
    {"kind": "check", "text": "From your eliminations I'm starting to think you want a long coat. Should I filter for long ones?", "hypothesis_id": 31}
  ],
  "candidate_changes": [
    {"product_id": 54, "change": "added", "reason": "the warmest long coat under €200"},
    {"product_id": 41, "change": "eliminated", "reason": "you said the short ones felt like city jackets"}
  ],
  "notes_added": [{"note_id": 77, "product_id": 60}]
}
```

## 10. External API
### 10.1 REST for the UI (all need the bearer key)
| Method and path | Agent? | Returns |
|---|---|---|
| `GET /projects` | no | the user's projects with title, status, candidate count, unread feed count |
| `POST /projects {title?, message}` | **yes** | creates the project and runs the first turn → the turn response |
| `GET /projects/{id}` | no | the brief, constraints, hypotheses, axes |
| `GET /projects/{id}/candidates?status=` | no | products with image, best offer (price, shop, trend), offer count, note count |
| `GET /products/{id}` | no | the product, all its offers, notes |
| `GET /offers/{id}/history` | no | price points for the chart (one series per offer = one column per site in the sketch) |
| `GET /projects/{id}/messages` | no | the chat |
| `POST /projects/{id}/chat {message}` | **yes** | the turn response |
| `POST /projects/{id}/notes {product_id, text}` | no | the stored note (wakes nothing) |
| `GET /projects/{id}/notes` | no | all notes |
| `GET /projects/{id}/feed?since=` | no | feed items; marks them seen for the UI |
| `POST /projects/{id}/buy {offer_id}` | no | the link; frees the monitors |
| `POST /webhooks/keenable` | no | verifies the signature, stores an event, runs the deal rule |
| `GET /health` | no | ok, plus the number of monitors in use |

**Trend** for the candidate list: the direction of the offer's last points (falling, flat, rising), plus a flag
when the current "was" price is a fake sale.

### 10.2 MCP tools for client agents
Each tool's description is written so the client agent knows when to call it:
- `list_projects()`
- `create_project(request)`
- `chat(project_id, message)` (returns the turn response; the client agent should pass the `questions` on to its human)
- `add_note(project_id, product_id, text)`
- `get_candidates(project_id)`
- `get_product(product_id)`
- `get_price_history(offer_id)`
- `get_updates(project_id, since?)`
- `buy(project_id, offer_id)`

## 11. Deferred (on purpose)
- **CREEM payments** (Yoojin). The hook: `charge(user, action)` is called before `create_project`, `promote` and
  a confirmed deal. It returns ok for now; later it either debits credits or returns a CREEM checkout link,
  which the turn response passes on.
- **Demo shop page** (`/demo-shop/{item}` with a price we control, for a live drop on stage).
- **The CREEM-seller exception:** automatic purchase by the agent for items sold through CREEM.
- Streaming turn progress (SSE), answer chips, email or Discord alerts, sellers' pages.

## 12. Build order
1. Skeleton: FastAPI app, schema, seed user, auth, the read-only REST endpoints with fixture data. The frontend
   can start against it.
2. Keenable client: search, fetch with prompt, SELECT, Time Machine, monitors. Tested against the real API.
3. Agent v1: tool runner, purpose-made tools for the first round (`set_axes`, `find_candidates`,
   `add_candidates`, `respond`) → `POST /projects` works end to end.
4. Narrowing: notes, hypotheses, constraints, eliminate and shortlist.
5. Offers and history: `inspect_offer`, `find_offers`, `price_history` with the verdict.
6. Tracking: `watch`, the webhook endpoint, the deal rule, event turns, the feed.
7. Scheduler jobs; MCP server; deploy to Verda.

## 13. Open questions
- What the UI needs beyond these endpoints (the frontend person should read §9–10 and say).
- The monitor schedule for watched offers: every 6 h? It's free, but each run counts toward our Keenable quota.
- How we test the narrowing without spending credits: a recorded fixture set of products for development.
