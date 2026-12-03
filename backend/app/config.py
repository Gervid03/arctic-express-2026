"""Settings from the environment (.env in backend/ or the repo root). Never commit secrets."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND / ".env")
load_dotenv(BACKEND.parent / ".env")

DB_PATH = os.getenv("DB_PATH", str(BACKEND / "data" / "arctic.db"))
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
MODEL = os.getenv("AGENT_MODEL", "claude-opus-5-5")  # Opus reads preferences far more richly (the visible tags)
EFFORT = os.getenv("AGENT_EFFORT", "low")
MAX_TOOL_ITERATIONS = int(os.getenv("AGENT_MAX_ITERATIONS", "24"))

KEENABLE_API_KEY = os.getenv("KEENABLE_API_KEY", "")
KEENABLE_BASE = os.getenv("KEENABLE_BASE_URL", "https://api.keenable.ai")
KEENABLE_WEBHOOK_SECRET = os.getenv("KEENABLE_WEBHOOK_SECRET", "")
# "1" = no network: canned search/fetch results (tests, offline demo)
KEENABLE_FAKE = os.getenv("KEENABLE_FAKE", "") == "1"

PUBLIC_URL = os.getenv("PUBLIC_URL", "")  # where Keenable's webhooks reach us
ADMIN_KEY = os.getenv("ADMIN_KEY", "")
SCHEDULER = os.getenv("SCHEDULER", "1") == "1"

# server/ (sellers, credits, CREEM): sponsored offers come from there
ADS_SERVER_URL = os.getenv("ADS_SERVER_URL", "")
ADS_PUBLIC_URL = os.getenv("ADS_PUBLIC_URL", ADS_SERVER_URL)  # what browsers use for the seller page
ADS_INTERNAL_KEY = os.getenv("ADS_INTERNAL_KEY", "")

MAX_WATCHED_PER_PROJECT = 5

# A public demo: anyone can sign up from the page, so model spend is capped.
OPEN_SIGNUP = os.getenv("OPEN_SIGNUP", "1") == "1"
SIGNUPS_PER_IP_PER_HOUR = int(os.getenv("SIGNUPS_PER_IP_PER_HOUR", "10"))
MAX_TURNS_PER_USER_PER_DAY = int(os.getenv("MAX_TURNS_PER_USER_PER_DAY", "40"))
MAX_TURNS_PER_DAY = int(os.getenv("MAX_TURNS_PER_DAY", "800"))
TURN_TIMEOUT_S = 180
