"""Create the agent wallets in Creem: one customer + one credit account per agent, then credit
this month's budget. Safe to re-run: existing customers/accounts are reused and the monthly
allocation uses a fixed idempotency key (alloc-<agent>-<YYYY-MM>), so it is credited once.

Usage:
  python scripts/setup_creem.py              # set up every agent in AGENT_BUDGETS
  python scripts/setup_creem.py --check      # only verify the key and show what would happen
  python scripts/setup_creem.py --month 2027-01   # allocate a new month's budget

Needs in .env: WALLETS=1, CREEM_API_KEY (creem_test_… while building), CREEM_AGENT_EMAIL
(e.g. ops+{agent}@yourcompany.com; each agent needs its own Creem customer email),
AGENT_BUDGETS (EUR per agent per month). A live key also needs CREEM_ALLOW_LIVE=1.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
import wallets  # noqa: E402
from creem_client import CreemError  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--check", action="store_true", help="verify the key only, change nothing")
ap.add_argument("--month", help="allocation label, default: current month (YYYY-MM)")
args = ap.parse_args()

if not wallets.enabled():
    sys.exit(f"Wallets are {wallets.mode()}. Set WALLETS=1 and a creem_test_ key "
             "(or CREEM_ALLOW_LIVE=1 for a live key).")
template = os.getenv("CREEM_AGENT_EMAIL", "")
if "{agent}" not in template:
    sys.exit("Set CREEM_AGENT_EMAIL with an {agent} placeholder, e.g. ops+{agent}@yourcompany.com")

c = wallets.creem()
print(f"Creem {'TEST' if c.test_mode else 'LIVE'} mode")
try:
    c.list_accounts(limit=1)
    print("[ OK ] key works and the customer-credits API is available")
except CreemError as e:
    sys.exit(f"[FAIL] customer-credits API: {e.status} {e.body}\n"
             "       The credits feature may not be enabled for this store: ask Creem support.")

budgets = wallets.budgets_eur()
total = sum(budgets.values())
print(f"Agents: {', '.join(f'{a} €{v:,.2f}' for a, v in budgets.items())}  (total €{total:,.2f}/month)")
if args.check:
    sys.exit(0)

for agent, eur in budgets.items():
    email = template.format(agent=agent)
    out = wallets.setup_agent(agent, email)
    alloc = wallets.allocate(agent, eur, args.month)
    bal = (wallets.wallet(agent) or {}).get("balance") or 0
    print(f"[ OK ] {agent}: account {out['account_id']}  +€{eur:,.2f} ({alloc['transaction']})"
          f"  balance €{bal / wallets.MICRO:,.2f}")
print("Done. Open /budgets with your ADMIN_KEY to see the dashboard.")
