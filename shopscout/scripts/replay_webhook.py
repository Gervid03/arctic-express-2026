"""Demo safety net: send a correctly signed `monitor.page.changed` event to your server,
so the 'price dropped!' moment works even if no real change happens during the pitch.

Usage:
  python scripts/replay_webhook.py --user tok_alice_7f3k --url https://shop/x --old 129 --new 89
  (optional) --server http://localhost:8000
"""
import argparse
import base64
import hashlib
import hmac
import json
import secrets
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import store  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--user", required=True)
ap.add_argument("--url", required=True)
ap.add_argument("--old", type=float, default=129.0)
ap.add_argument("--new", type=float, default=89.0)
ap.add_argument("--server", default="http://localhost:8000")
a = ap.parse_args()

# Reuse the user's real tracker for this URL if there is one, else make a demo tracker.
tracker = next((t for t in store.list_trackers(a.user) if t["url"] == a.url), None)
if tracker:
    monitor_id, secret = tracker["monitor_id"], store.tracker_secret(tracker["monitor_id"])
else:
    monitor_id = "mon_demo_" + uuid.uuid4().hex[:12]
    secret = None
if not secret:
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(24)).decode()
    store.add_tracker(monitor_id, a.user, a.url, a.new, "demo", secret)

event_id = "evt_" + uuid.uuid4().hex
summary = f"Price dropped from {a.old:g} EUR to {a.new:g} EUR."
event = {
    "id": event_id, "type": "monitor.page.changed",
    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "metadata": {"user": a.user},
    "data": {
        "monitor_id": monitor_id,
        "run": {"changes": {"changed": True, "notified": True, "baseline": False, "version": 3,
                            "source": "live", "summary": summary,
                            "items": [f"Price: {a.new:g} EUR (was {a.old:g} EUR)"],
                            "diff": {"ratio": 0.02, "added": [f"{a.new:g} €"],
                                     "removed": [f"{a.old:g} €"]}}},
        "page": {"url": a.url, "title": "Tracked product", "version": 3, "source": "live",
                 "summary": summary, "items": [f"Price: {a.new:g} EUR (was {a.old:g} EUR)"]},
    },
}
body = json.dumps(event).encode()
ts = str(int(time.time()))
key = base64.b64decode(secret[len("whsec_"):])
sig = base64.b64encode(hmac.new(key, f"{event_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
r = httpx.post(f"{a.server}/keenable-webhook", content=body, headers={
    "content-type": "application/json", "webhook-id": event_id,
    "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"})
print(r.status_code, r.text)
