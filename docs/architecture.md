# Architecture (team meeting, 3.12 ~12:07–12:46)

This is what we decided in the planning meeting, plus answers to the questions we left open. The transcript stays out
of the repo. Idea background: [`ideas.md`](ideas.md). API details: [`keenable.md`](keenable.md), [`creem.md`](creem.md).

## The shape
A **shopping research service** that a person or their own AI agent can use. It has two front doors onto the same backend:
- **Web UI** (Lovable): a person uses it directly.
- **MCP server**: the client's own agent (Claude, ChatGPT, …) talks to us over MCP. That agent belongs to the client, not to us.
  What it says to its human is not our business; our job is the information it asks us for.

```
person ──► Web UI ─┐
                   ├─► our backend ──► inside agent (Claude) ──► Keenable: search/fetch · Monitors · Time Machine
client agent ─► MCP┘        │                │
                            │                └─► scheduler (plain code: re-checks, new-offer searches)
                            └─► database (users, projects, preferences, candidates, price history)
                            └─► CREEM (payments)
```

**Why an agent sits inside, not just rules:** requests come in as sloppy natural language ("blue, but cheap matters more
than blue"). An agent with Keenable's tools can search, judge candidates and keep track of preferences. Rules would
shrink us to a thin wrapper around Keenable's own MCP. **The scheduler itself is plain code.** The agent decides
what goes on it; the scheduler just runs it.

## Data model
- **User** → many **projects** ("winter jacket", "laptop").
- **Project** → the **chat** (person or their agent ↔ the inside agent) and the **preferences/filters** pulled out
  of it (type, warmth, size, colour, budget, shipping country, deadline, platforms).
- **Project** → **candidates**: product, shop, price, options/sizes, URL, image, reviews, source. Also each
  candidate's **price history** and **watch status** (Monitor id, last check).
- **Alerts**: a sale, a size back in stock, a price under the target.

## The flow (UX)
1. "I want a jacket" → a **wide** set of candidates straight away (rain coat, warm winter jacket, kids' jacket).
2. The chat narrows it. The candidates also feed the chat ("these kinds exist, these are popular, reviews say…").
3. With **about 10** left, the person marks which they like and which they don't. We **track** the ones they keep.
4. "Tell me when there's a sale" → a notification when a real deal shows up → the person OKs it → buy.

One exact product is still worth tracking: the same model is sold by several shops at different prices.

## Keenable: what does what
- **Search / Fetch:** finding candidates and reading product pages.
- **Monitors:** tracking. **They fire on their own:** Keenable runs each monitor on its schedule (at least 10 min apart)
  and POSTs a signed webhook (`monitor.page.changed`) to us. We don't poll. To check on the spot (the demo),
  call `POST /v1/monitors/{id}/trigger`.
- **Time Machine: enabled for our org (verified 12:54).** It gives a price history for a page **we started tracking
  today**: `versions` shows when Keenable captured it, and `fetch` with `as_of` reads the price at each capture.
  - **Demo-grade find:** zio.fi's Sorel Joan FRWD Cozy shows "32% off, €149 (was €219)" today, and **showed the same
    on Keenable's 31 May 2026 capture**. That "sale" has run for at least 6 months, so €219 is not a real prior price.
    This is exactly what the agent should catch.

## Payments (CREEM): still open
What came up in the meeting:
- **People pay**, either per project (one-time) or by subscription (many projects).
- **Sellers/advertisers pay** for placements that match what the agent is looking for ("like Google"). That gives
  money coming in on CREEM and money going out.

Already in [`ideas.md`](ideas.md):
- a share of the **verified saving** from CREEM credits;
- **deal verdicts sold per call** to other people's agents, on CREEM credits.

> Claude's note: paid seller placements cut against our strongest pitch line, *"we're paid by you, not by the shops,
> so the agent has no reason to push one shop."* A judge will ask about it. We can take one of two lines: (a) drop
> ads; or (b) keep them, label them, keep them out of the ranking, and let only sellers whose price is verified
> against the 30-day prior price buy one. Decide before the pitch is written.

Unanswered from the meeting: "why would agents need to be paid?" One answer: it's the client's agent that pays us
per call, not us paying agents.

## Out of scope today
Security (man-in-the-middle and so on). We agreed this is a hackathon prototype.

## The split
- **UI**: Lovable. Project list, the chat, the candidate grid, the price-history chart.
- **Backend + DB + MCP server.**
- **Inside agent + Keenable**: prompts, tools, Monitors and their webhook, Time Machine history.
- **Payments**: CREEM sandbox, checkout, webhook, credits.
