# Ideas

The bar, from the criteria: **both CREEM and Keenable carry weight** (a paywall bolted on isn't "central"), a
buyer and a price that make sense, something a room of judges hasn't seen seven times already, and a demo that
runs in 90 seconds. Round 1 is 8 teams a room and only the top 2 go on, so the demo needs one moment people
remember.

## Lead candidate: the wishlist agent (proposed 3.12, ~09:40)
You tell it what you want, in plain words and without a deadline: "warm winter boots, size 44, waterproof,
under €150." It finds the shops that sell that, starts watching the right product pages, and sends you an offer
when a real deal shows up. If you OK it, the purchase goes ahead.

**Keenable carries the agent**
1. **Discovery:** Search, or one SELECT query, turns the wish into a table of candidate products across shops
   (product, shop, price, sizes, URL, source). Skip shops whose pages come back with a fetch `error` (some block
   crawlers).
2. **Tracking:** one **page monitor** per chosen product page: `type: "page"`, `page.watch_for: "price drops,
   discount codes, size 44 back in stock"`, an `output_schema` that reads `price_eur`, `prior_price_eur` and
   `sizes_in_stock`, a schedule of 1 h (runs must be at least 10 min apart), and our webhook. **EU shops must show
   the lowest price of the 30 days before any announced reduction**, so `prior_price_eur` tells a real deal from a
   fake "was €199" banner. Add one **topic monitor** ("winter boots sale Finland") for offers on shops we don't
   track yet.
3. **Alerts:** the signed `monitor.page.changed` webhook → the backend checks the change against the wish (target
   price, size, prior price) → the offer goes to the user.

**CREEM has to carry the money, or it's a paywall bolted on.** The boots are bought at the shop, not through
CREEM, so a plain subscription loses the integration criterion, and the business question will be "Keepa and
Honey are free, why pay?" The fix:
- **Pay per verified saving.** Tracking is free. When you OK a deal you pay a share of the saving (say 10%, capped
  at €5), debited from **CREEM customer credits** topped up through a CREEM checkout. The saving is measured
  against the 30-day prior price, not the shop's banner. Pitch line: *we're paid by you, not by the shops, so the
  agent has no reason to push the shop that pays it most.*
- **The OK is the CREEM flow:** approve → the credits debit (or a checkout when the balance is short, test card
  `4111…`) → the webhook confirms → the agent hands over the shop's cart link.
- **Stretch:** for things sold through CREEM (software, courses, templates), the OK completes the purchase inside
  CREEM and the license key comes back to the agent, which is what CREEM's agentic marketplace is for. Ask at the
  10:30 CREEM workshop whether a buyer agent can query marketplace listings from a sandbox.

**Costs:** Monitors are free for now (up to 100 active per org); search and fetch cost $4 per 1,000 after the
free 100,000 a month. A wish costs cents to track.

**Demo (90 s):** "I need winter boots for Lapland by Friday" → the agent finds the shops live → shows the monitors
it set up this morning → a price drop → the offer arrives → OK → CREEM debit or checkout → cart link. Prices won't
drop on cue, so the live drop happens on **our own test product page**: change its price, run the monitor now
(`POST /v1/monitors/{id}/trigger`), and the run is done seconds later. Say on stage that it's our test page.

**Risks:** a new topic monitor is empty for minutes to hours, so create the demo monitors before lunch.
Auto-checkout at third-party shops (forms, stored cards) is the riskiest part to build and the demo doesn't need
it: the OK hands over the cart link.

### The special feature (options, 3.12 ~10:00)
1. **Deal verdicts sold to other agents (pick).** Every wish we track builds a verified price history (page
   monitor versions, the 30-day prior price, Keenable Time Machine for older captures). We sell that as a paid
   tool, *"is €129 for these boots a real deal?"* → verdict, evidence, price history, sources. Shopping agents
   (Claude, ChatGPT, anyone's) call it over MCP and pay per call from **CREEM credits**; at zero they get a CREEM
   checkout link to hand their human, and carry on after the webhook. Two customers on two CREEM flows: people pay
   a share of the saving, machines pay per verdict. Pitch: *every wish is a sensor; the network of wishes is the
   product.* Demo: a second agent asks about a price mid-chat, runs out of credits, the human pays with `4111…`,
   the verdict arrives.
2. **Wait or buy now, with a price shield.** For a deadline ("by Friday"), the agent estimates the chance of a drop
   before the deadline from the price history and says wait or buy. Buy now → it keeps watching through the EU
   14-day withdrawal window and tells you to claim the shop's price match or return and rebuy if the price drops.
   The shield's fee is **priced per item from that item's volatility** and created live as a CREEM product and
   checkout by the agent. Most "pricing science"; the fee logic needs care to read as fair.
3. **Auto-buy with a pre-approved limit, where CREEM sells it.** "If it's ≤ €X, just buy it": for digital goods
   sold through CREEM the agent completes the purchase and gets the licence key back. Only real if CREEM's
   marketplace is reachable from a sandbox today (ask at 10:30).

## CREEM's three ideas (inspiration, not expectations)
1. **Pricing Lab.** Take a product idea or URL, find the closest competitors with Keenable Search, turn their
   pricing pages into one sourced table with Keenable SELECT, show how those prices changed with Time Machine,
   pick a pricing model, create every tier in a CREEM sandbox (no keys, no dashboard) and run test checkouts to
   prove each works. The result: a store priced from real data that you can actually pay in.
2. **"Add payments to my repo" agent.** Point it at a GitHub repo; it reads the CREEM docs and the framework's
   docs through Keenable, spins up its own CREEM sandbox, writes the checkout and webhook integration, fires test
   webhooks until everything passes, and hands back a pull request with a working paid flow. Developers pay per
   integration through CREEM, so the agent sells the exact thing it builds.
3. **An agent that sells to agents.** A paid endpoint other AI agents call for something they can't easily get
   alone (enriched company data, verified facts, fresh prices), powered by Keenable. Calling agents pay per
   request with CREEM credits, so the only customers are machines. Hard engineering around metering, credits and
   reliability; CREEM calls it the most forward-looking of the three.

Expect several teams in every room to build one of these as written. If we take one, it needs a twist.

## Our candidates

### A. Paid web-data endpoints for agents, with the creator paid too (CREEM idea 3, generalised)
Anyone turns a web question into a **paid tool**: "Nordic seed rounds in the last 30 days: company, amount,
investors, source." Keenable answers it (SELECT for the table, Search + Fetch for the evidence, Monitors to keep
it fresh). Agents call it over MCP or HTTP and pay per row from **CREEM customer credits**; when the balance hits
zero the tool returns a CREEM checkout link the agent hands its human, the `checkout.completed` / credits webhook
tops it up, and the agent carries on. Stretch: the creator of the query gets a share through CREEM split payments.
- **CREEM:** sandbox store made by the agent itself, credit packs, metering, webhooks, (splits).
- **Keenable:** the product *is* Keenable data with sources.
- **Who pays:** agent builders who need fresh, sourced data; price per row or per call, packs of €10/€50.
- **Demo moment:** Claude runs out of credits mid-task, the human pays with `4111…`, the agent continues.
- **Risk:** metering and idempotency bugs; SELECT is MCP-only, so the server talks MCP to it.

### B. Leak-free backtests for forecasting agents (Time Machine)
Ask an agent a question *as of a past date*: it may only use Keenable Time Machine, so nothing published later
can leak in. Then score its answer against what actually happened (current Keenable). Sell evaluation runs per
question with CREEM credits to agent builders, AI evaluators and funds.
- **Most original** of the set, and a natural fit for a boat fleet (one VM per backtest) for the boat challenge.
- **Risk:** Time Machine is Early Access and must be switched on for our org; ask Keenable first thing. The
  business case is narrower, so the pitch has to sell it.

### C. Pricing Lab with real pricing science (CREEM idea 1, done properly)
CREEM's idea, plus what a pricing desk actually does: place each tier against the competitor distribution
(SELECT table with sources), read the history (Time Machine: who raised, who cut, which tiers died), estimate
willingness to pay, then create the tiers in a CREEM sandbox and prove each checkout. Keenable Monitors watch the
competitors' pricing pages afterwards and flag a change. Sold per report or as a monthly watch.
- **Safest integration story**: it's the showcase CREEM wrote for both tools.
- **Risk:** the most crowded idea in the building.

### D. "Add payments to my repo" (CREEM idea 2)
The cleanest demo (a repo goes in, a PR with a passing paid flow comes out) and the heaviest engineering. Keenable
is a docs reader here, which a judge may score as less central.

## Claude's pick
> Superseded (3.12, ~09:40): the wishlist agent at the top is the lead. The pick below was made before it.

**A**, with C's pricing logic as the price list. It makes both tools load-bearing (the data *is* Keenable, the
money *is* CREEM credits), the buyer and the price are concrete, and the out-of-credits → pay → continue moment
lands in 90 seconds. Go for **B** instead if Keenable switches Time Machine on for us before ~10:30 and the team
wants the more original story.

## Side challenges worth stacking
- **Verda** (cheap to add): run one real part on Verda, e.g. the LLM extraction on Verda's Inference API
  (open-weight models) or the backend on a CPU instance; document why; post the summary link in Verda's Discord
  channel. €500 of credits from the event code.
- **boat** (only if it fits): judged purely on technical novelty with baselines and rerunnable numbers; B's
  fleet of backtests is the natural fit. Kirill judges before 18:15.

## First hour (09:30–10:30)
1. One script that proves the plumbing: create the CREEM sandbox, create a product, open a checkout, pay it with
   the test card, receive the signed webhook (`creem listen`), and run one Keenable search + fetch.
2. Get a Keenable API key (the venue's keyless quota is shared per IP) and ask about Time Machine.
3. Decide the idea by 10:30 (the CREEM workshop is at 10:30, Keenable's at 11:30: one person goes to each).
