# Keenable cheat sheet

Keenable is **web search and page fetch for AI agents, on its own index**. Read on 3 Dec 2026 from
docs.keenable.ai (index: docs.keenable.ai/llms.txt; full docs: `scripts/fetch-docs.sh` →
`vendor-docs/keenable-llms-full.txt`; the docs are also an MCP server, `keenable-docs` in `.mcp.json`).

## Products
| Want | Use | Access, price |
|---|---|---|
| Pages about a topic, ranked, with excerpts | **Search** `POST /v1/search` | keyless or key |
| A URL as clean markdown, or only the part a prompt asks for | **Fetch** `POST /v1/fetch` (up to 20 URLs a call) | keyless or key |
| A **table** built from live web results, from one SQL query | **SELECT** (MCP server `https://select.keenable.ai/mcp`) | free Keenable account; $0.10 per successful query |
| The web **as it was on a past date** (no later page can appear) | **Time Machine** `POST /v1/time-machine/{search,fetch,versions}` | key, Early Access: **switched on for our org (3.12, 12:54)** |
| New pages about a topic, or changes to one page, as they appear | **Monitors** `/v1/monitors` (webhook, schedule or MCP) | key; **free for now**, up to 100 active |
| Pay per call with no account | **x402**: USDC on Base, $0.01 per search or fetch | wallet |

Time Machine is **on for our org** (checked 3.12 12:54: search, fetch and versions all answer).

## Keyless (no account)
```bash
curl -s -X POST https://api.keenable.ai/v1/search/public \
  -H "Content-Type: application/json" -H "X-Keenable-Title: arctic-express" \
  -d '{"query": "creem merchant of record pricing", "max_results": 5}'
curl -s -X POST https://api.keenable.ai/v1/fetch/public \
  -H "Content-Type: application/json" -H "X-Keenable-Title: arctic-express" \
  -d '{"urls": ["https://www.creem.io/pricing"]}'
```
- Keyless calls **must name the app** in `X-Keenable-Title` (else `400 missing_app_title`). Limit: 1,000 an hour
  and 10 a second **per IP, shared**: the whole venue may sit behind one IP, so get a key.
- With a key: `POST /v1/search` and `/v1/fetch` with `X-API-Key: keen_...` (from `KEENABLE_API_KEY`). A free
  account gets **100,000 requests a month**, then $4 per 1,000. 10 requests a second per org, no hourly cap.
  Keys at app.keenable.ai/console, or `keenable login` (device login).

## Search
Body: `query` (operators: `"exact phrase"`, `site:a.com OR site:b.com`, `-site:a.com`, `-"phrase"`; `OR` in
capitals), `max_results` 1–50, `snippet_max_length` 180–10,000, `mode` `pro` (default, deeper) or `realtime`
(fastest), date filters (`published_after`, `published_before`, relative like `7d`), `site`,
`exclude_domains`, `moderation`. Response: `{"query","mode","results":[{"title","url","snippet","published_at"}]}`.
The SDKs' `to_context()` / `toContext()` gives a numbered `[1] Title (url)` block a model can cite.

## Fetch
Body: `urls` (≤20; ≤10 keyless), `content.prompt` (content becomes the answer written from the page; prompt
≤2,000 chars), `max_chars`, `retrieval.max_age_hours` (`0` = read live from the source, billed `fetch.live`;
`-1` = stored copy only). **Check each result**: an unreadable page (paywall, block) comes back with `error`
instead of `content`, e.g. `target_paywalled`; fetch the next result then. Response per page: `url`, `title`,
`content`, `truncated`, `total_chars`.

## SDKs (all work keyless by default)
- Python: `pip install keenable` → `from keenable import Keenable; Keenable().search("q", max_results=3)`;
  `client.fetch(urls, prompt="...")`; `AsyncKeenable`.
- TypeScript: `npm install keenable` → `new Keenable().search("q", { maxResults: 3 })`.
- Go and Rust too. Tool-calling helpers (`TOOLS`, `run_tool_call`) for OpenAI-compatible clients, plus
  ready tool definitions for the Anthropic Messages API (docs page `tool-calling/anthropic`).

## SELECT
Plain-language question → the agent writes **one read-only `SELECT` in DuckDB SQL** → the server searches,
fetches, extracts the asked-for fields with an LLM, dedupes and **returns rows with sources**. One call covers
many pages. MCP only: `https://select.keenable.ai/mcp` (sign-in, or `X-API-Key` header). Playground:
app.keenable.ai/select/start. Recipe: "enrich a list with web data in one SELECT query".

## Time Machine (Early Access)
- `POST /v1/time-machine/search` with `as_of`: searches the web as Keenable captured it then.
- `POST /v1/time-machine/fetch`: up to 10 pages as they were at `as_of`.
- `POST /v1/time-machine/versions`: when Keenable captured one page ($0).
- Shapes that work (checked 12:54): `as_of` must be RFC 3339 **with a time zone** (`"2026-06-01T00:00:00Z"`, a
  bare date is a 400). `fetch` takes `"urls": [...]` (up to 10; `"url"` is rejected), and a page Keenable hadn't
  captured by then comes back with `"status": "not_captured"`. `versions` is a **POST** with `{"url": ...}`, newest
  capture first. A shop's product page may have a single capture; a big shop's home page has dozens.
- $4 per 1,000 searches or pages; 20 requests a second; cost in each response's `usage.total`.
- What it enables: price history of a competitor's pricing page; **leak-free backtests** (an agent that only
  sees what was knowable on a date).

## Monitors
Create with `POST /v1/monitors` (a topic in plain words, or `"type": "page"` for one URL; optional cron
schedule, source sites, webhook; send an `Idempotency-Key`). A new topic monitor is empty for minutes to hours:
create it early. Webhook `monitor.result.found`, signed (Standard Webhooks). Results:
`GET /v1/monitors/{id}/results`; a page monitor's history: `GET /v1/monitors/{id}/versions`. Pause with
`PATCH {"status":"paused"}`.

## Errors and limits
`402` = out of credits: don't retry · `429`: wait `Retry-After` · `5xx`: check status.keenable.ai ·
keyless and default-policy queries are logged by Keenable: no secrets or personal data in queries.
