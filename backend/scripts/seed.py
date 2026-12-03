"""Create a demo user and print its API key:  uv run python scripts/seed.py "Demo user" """
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, services  # noqa: E402

db.init()
uid, key = services.create_user(sys.argv[1] if len(sys.argv) > 1 else "Demo user")
print(f"user #{uid}  api key: {key}")
