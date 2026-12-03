# Ideas

The bar, from the criteria: **both CREEM and Keenable carry weight** (a paywall bolted on isn't "central"), a
buyer and a price that make sense, something a room of judges hasn't seen seven times already, and a demo that
runs in 90 seconds. Round 1 is 8 teams a room and only the top 2 go on, so the demo needs one moment people
remember.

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
