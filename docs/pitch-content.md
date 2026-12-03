# Pitch deck content (draft)

Content for the deck, not the deck itself. Product name: **Truesale** (decided 3 Dec, ~17:20).

**Timing.** Written for a 3-minute talk. Check the slot: per `CLAUDE.md`, round 1 is **1:30 pitch + demo** and
1:30 Q&A, the final is **2:30**. A 1:30 cut is at the end.

| # | Slide | Time |
|---|---|---|
| 1 | Title | 0:10 |
| 2 | Problem | 0:25 |
| 3 | What we offer (buyers / sellers) | 0:30 |
| 4 | How it works (with demo) | 0:55 |
| 5 | Strengths | 0:30 |
| 6 | Business impact + market size | 0:30 |
| A1–A3 | Appendix: CREEM, Keenable, demo screens | Q&A only |

---

## 1. Title
- **Truesale: shopping research for people and their AI agents**
- One line: *Tell it what you want. It finds it, checks whether the deal is real, and tells you when to buy.*
- Footer: Keenable × CREEM · team name

> Script: "Would you trust your AI assistant when it says *this is on sale*?"

## 2. Problem: shopping with ChatGPT or Claude today falls short

**Example (one chat screenshot on the slide).**
> "I'm going to Lapland. Find me waterproof winter boots, size 44, under €150."

You get five boots from blog round-ups, prices of unknown age, and "32% off, great deal!". Ask again next week
and you start from zero.

**Why it falls short**
1. **One answer, then done.** Prices change daily, but the answer is a snapshot. Nobody keeps watching and tells
   you when the price drops.
2. **It trusts the shop's banner.** Without price history there is no way to tell a real deal from a fake one.
   Real case: zio.fi shows Sorel Joan boots at "32% off, €149 (was €219)" today, and Keenable's Time Machine shows
   **the same "sale" on its 31 May capture**. Six months of "sale" means €219 was never the real price.
3. **It can't line up the same product across shops.** Names, variants and sizes differ per shop, sources get
   mixed and links go stale, so "where is this exact item cheapest?" is hard to answer.
4. **No memory of your needs, no way to act.** Size, budget and "blue is nice but price matters more" have to be
   repeated every time, and the conversation stops the moment something needs paying for.

> Script: "AI will answer your shopping question. But the answer only lives for a day, and it can't tell you
> whether the deal is real."

*Note for Q&A: ChatGPT has shopping research and memory features. Don't claim it "can't shop"; the point is no
continuous tracking and no verified price history.*

## 3. What we offer

**Buyers (people and their AI agents)**
- One project per thing you want to buy (e.g. a winter jacket).
- Narrow it down in a chat → compare candidates → price history and a verdict ("good time to buy" / "wait") →
  an alert when a real deal shows up.
- Web app and MCP server on the same backend: anything a person can do, their agent can do too.

**Sellers**
- Offers are shown only to shoppers whose project actually fits them (€5 per 100 deliveries).
- A dashboard: deliveries, how many shoppers match right now, anonymized demand by category.
- Rules: always labeled "Sponsored", never mixed into the agent's ranking, never shown on concierge projects.

## 4. How it works (with the demo)
1. "Warm winter jacket under €150, blue" → **Keenable Search + Fetch** finds candidates across shops and pulls
   out products and prices.
2. Open a candidate → **Keenable Time Machine** shows its past prices → fake-sale verdict, and the same product
   compared across sellers.
3. Start tracking → **Keenable Monitors** watch the pages → a notification when there is a really good deal.
4. Hit a paid feature → upgrade through **CREEM** (subscription, project pass or wallet credits).
5. **Agent moment:** Claude picks up the same project over MCP → runs out of credits → hands its human a short
   payment link → the human pays with the test card → the agent carries on. The activity feed shows 🤖.

> Script: "This is the part to remember: when the agent gets stuck, it hands you a payment link, and when you
> pay, it continues on its own."

## 5. Strengths

### For buyers: less time, less effort, less money
- **Time and effort.** Opening tabs for every shop and checking prices for weeks becomes one chat and one
  notification. Say your needs once; the project remembers them.
- **Money.** You only hear about real deals, so you don't buy into fake sales, and you get the cheapest seller
  for the same product.
  - Worked example (illustrative, not measured): the €149 "sale" boots are really the everyday price. Waiting for
    a real drop to €119 saves **€30**. A 30-day hunter pass costs **€2**. The fee pays for itself many times over.
- **Your own AI assistant can use it, in plain words:**
  - "The ChatGPT or Claude you already use can work on your shopping project for you."
  - "When money is needed, it sends you a payment link, and it only spends up to the limit you set."
  - "Whether you use the app or ask your assistant, it's the same project."

### For advertisers: target the agent's preferences, not just the eyeballs
- **The shift.** Meta won advertising by owning the feed and its algorithm. As buying decisions move to AI
  agents, the new channel is the **agent and the purchase criteria it carries**. Ads that don't fit those criteria
  will simply not be considered.
- **How we do it (implemented):**
  1. **Preferences become structure.** From the chat we extract hard requirements (budget, size, shipping
     country), weighted soft preferences ("blue is nice, price matters more"), priorities and things to avoid.
  2. **Sellers describe products, not people.** They list objective facts (warmth, waterproof, sizes, ships to).
     They cannot pick shopper traits to target.
  3. **Matching.** Any broken hard requirement excludes the offer. Offers that pass are scored:
     60% weighted preference fit + 25% priority fit + 15% price verification.
  4. **Explainable and in the shopper's control.** Every offer carries its reason ("matches warmth and colour, no
     size info"), and shoppers can turn ads off, block sellers, or only see verified discounts.
- **The AI research angle.** What we do today is *preference elicitation* from natural language plus
  *multi-attribute utility* scoring with hard-constraint filtering. Next step (not built yet, say "next"):
  learn the weights from what users keep and reject, i.e. pairwise preference learning from implicit feedback.
- **Why advertisers win.** Every delivery reaches a shopper with confirmed intent whose criteria the product
  meets, so no wasted impressions, and the dashboard shows the live matching audience.

## 6. Business impact: we can build real revenue streams

### Revenue streams, and how each one works
1. **Subscriptions (people).** A monthly plan sells how many projects you can run at once (Basic free, Plus,
   Pro). A free first week on Plus lowers the entry barrier; CREEM's customer portal handles self-service.
2. **Project passes (people and agents).** No subscription: one project for 30 or 90 days, paid by card or from
   the wallet. An agent can buy one **without a human in the loop**.
3. **Agent wallet.** A human tops up once and sets a spending limit; their agents spend from it. Agents paying
   directly is a revenue channel of its own.
4. **Ad credits (sellers).** Prepaid credits, charged only when an offer reaches a matching shopper.

> Key line: "Money comes in from people, from their agents and from sellers, and all three already run through
> CREEM."

### Market size
| Layer | Figure | Source |
|---|---|---|
| Global e-commerce (buyers' spend) | **$6.4T** in 2025 (20.5% of retail) | eMarketer, Feb 2025 |
| Agentic commerce | **$190–385B** of US e-commerce by 2030 (10–20% share); up to **$3–5T** of global sales orchestrated by agents by 2030 | Morgan Stanley, Dec 2025; McKinsey, Oct 2025 |
| Retail media (sellers' ad spend) | **$184B** in 2025 → **$312B** by 2030 | Forrester |
| Our first market: EU online shoppers | **78%** of EU internet users bought online in 2025, roughly **300M people** (our estimate: ~450M population × ~90% online × 78%) | Eurostat |

**Bottom-up (illustrative assumptions, not a forecast):** 0.1% of EU online shoppers (~300k) paying ~€3 a month
on average ≈ **€10M a year** from buyers alone, before seller ad credits. Say it as "even a tiny share is a real
business", not as a projection.

*The McKinsey and Morgan Stanley numbers measure different things (agent-influenced sales vs. agent-made
e-commerce spend). Quote them as a range, not side by side as if comparable.*

### Why the prices cover the costs (text only)
Keenable bills $4 per 1,000 searches or page reads, and Monitors, which do the price tracking, are free. A typical
project uses tens to hundreds of requests, from a few cents up to about €2, and pass prices sit above that. Card
payments carry a fixed fee per transaction, so small amounts go through one wallet top-up. Showing an ad costs us
no Keenable calls at all.

---

## Appendix

### A1. How we used CREEM
- **Subscriptions:** Plus and Pro, a 7-day free trial on the first Plus subscription, prorated upgrades,
  cancellation.
- **One-time payments:** wallet credits in multiples of 100 (CREEM `units`), six project-pass products, seller
  credits.
- **Customer credits:** the agent wallet and the seller ad balance: credit, debit (idempotent), balance and the
  ledger, which feeds the seller dashboard.
- **Customer portal:** invoices, card changes, cancellation.
- **Webhooks:** signature checks, duplicate-safe processing, and a sync fallback when a webhook is missed.
- **Setup as code:** one script creates and re-prices all 11 products.
- One line: *CREEM isn't a pay button for us; it is the ledger of an agent economy.*

### A2. How we used Keenable
- **Monitors:** keep track of prices, spot sales, and send a notification when there is a really good deal.
- **Time Machine:** check past prices to know what to expect, and compare different sellers of the same product.
- **Search and page summaries (Fetch):** find the products we're interested in and extract their prices.

### A3. Demo screens to capture
1. Projects grid with tier badges.
2. Chat + candidates panel, with the separate "Sponsored" row.
3. Price chart and verdict (the fake-sale case).
4. The paywall (402 options as buttons) → the CREEM checkout.
5. Activity feed with 🤖 agent actions.
6. Seller dashboard.

---

## 1:30 cut (round 1)
- Problem, 0:15: the Sorel fake-sale case only.
- What we offer + how it works, 0:50: mostly demo; keep the agent payment moment.
- Strengths + business, 0:25: "saves time and money, even after the fee", the three revenue streams, one market
  number ($6.4T e-commerce or $184B retail media).
- Close in one sentence.

## Still to fill in
- Product and team name.
- Final demo order once the UI (Lovable) and the Keenable parts are wired up.
- For a live price-drop alert: change the price on our own test page and trigger the monitor
  (`POST /v1/monitors/{id}/trigger`, see `docs/ideas.md`).

## Sources
- eMarketer, [Worldwide Retail Ecommerce Forecast 2025](https://www.emarketer.com/content/worldwide-retail-ecommerce-forecast-2025)
- Morgan Stanley, [Here Come the Shopping Bots](https://morganstanley.com/insights/articles/agentic-commerce-market-impact-outlook); [Digital Commerce 360 summary](https://www.digitalcommerce360.com/2025/12/09/morgan-stanley-ai-agentic-shoppers-385-billion-online-sales/)
- McKinsey, [The agentic commerce opportunity](https://www.mckinsey.com/capabilities/quantumblack/our-insights/the-agentic-commerce-opportunity-how-ai-agents-are-ushering-in-a-new-era-for-consumers-and-merchants); [Digital Commerce 360 summary](https://www.digitalcommerce360.com/2025/10/20/mckinsey-forecast-5-trillion-agentic-commerce-sales-2030/)
- Forrester, [Global Retail Media Spend To Top $300 Billion By 2030](https://www.forrester.com/blogs/global-retail-media-forecast-2030)
- Eurostat, [E-commerce statistics for individuals](https://ec.europa.eu/eurostat/statistics-explained/index.php/E-commerce_statistics_for_individuals); [78% of European internet users bought online in 2025](https://ecommercenews.eu/78-of-european-internet-users-bought-online-in-2025/)
- CREEM fees (3.9% + $0.40): [creem.io/pricing](https://creem.io/pricing)
- Keenable prices: `docs/keenable.md` (read from docs.keenable.ai on 3 Dec 2026)
