"""Run the whole demo locally with one command:   uv run demo.py

Starts server/ (sellers, credits, CREEM; fake payments unless CREEM_API_KEY is set) on :8787 and backend/ (the
research agent, the web UI, MCP) on :8000, seeds a demo shopper and a demo seller, and prints the link.
Needs: uv, Node.js 22+, and in .env (repo root or backend/) ANTHROPIC_API_KEY and KEENABLE_API_KEY.
Ctrl+C stops both.
"""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVER, BACKEND = ROOT / "server", ROOT / "backend"
WIN = os.name == "nt"


def env_file(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if v.strip() and not v.strip().endswith("..."):  # .env.example placeholders count as unset
                    out[k.strip()] = v.strip()
    return out


def set_vars(path: Path, values: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    keys = set(values)
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() not in keys]
    lines += [f"{k}={v}" for k, v in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def wait(url: str, secs: int = 90) -> bool:
    for _ in range(secs):
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:
            time.sleep(1)
    return False


def main() -> None:
    for tool in ("uv", "npm"):
        if not shutil.which(tool):
            sys.exit(f"{tool} is missing: install uv (https://docs.astral.sh/uv/) and Node.js 22+.")
    keys = {**env_file(ROOT / ".env"), **env_file(BACKEND / ".env")}
    missing = [k for k in ("ANTHROPIC_API_KEY", "KEENABLE_API_KEY") if not keys.get(k)]
    if missing:
        sys.exit(f"Put {', '.join(missing)} in backend/.env (see .env.example), then run again.")

    # one shared secret between the two servers, created once
    internal = env_file(SERVER / ".env").get("ADS_INTERNAL_KEY") or keys.get("ADS_INTERNAL_KEY") or secrets.token_hex(16)
    if not (SERVER / ".env").exists():
        shutil.copy(SERVER / ".env.example", SERVER / ".env")
    srv = {"ADS_INTERNAL_KEY": internal, "SCHEDULER": "off"}
    for k in ("CREEM_API_KEY", "CREEM_API_BASE", "CREEM_WEBHOOK_SECRET"):
        if keys.get(k):
            srv[k] = keys[k]
    if keys.get("CREEM_API_KEY"):
        srv["CREEM_MODE"] = "live"
    set_vars(SERVER / ".env", srv)
    set_vars(BACKEND / ".env", {"ADS_SERVER_URL": "http://localhost:8787", "ADS_INTERNAL_KEY": internal})

    print("Installing (first run takes a minute)…")
    subprocess.run(["npm", "install", "--silent"], cwd=SERVER, check=True, shell=WIN)
    subprocess.run(["uv", "sync", "-q"], cwd=BACKEND, check=True)

    procs = [
        subprocess.Popen(["npm", "start"], cwd=SERVER, shell=WIN),
        subprocess.Popen(["uv", "run", "uvicorn", "app.main:app", "--port", "8000"], cwd=BACKEND),
    ]
    try:
        if not (wait("http://localhost:8787/healthz") and wait("http://localhost:8000/health")):
            sys.exit("A server did not start; see the output above.")
        seed = subprocess.run(["uv", "run", "python", "scripts/seed_demo.py"], cwd=BACKEND, capture_output=True, text=True)
        print(seed.stdout + seed.stderr)
        key = next((ln.split(": ", 1)[1] for ln in seed.stdout.splitlines() if ln.startswith("shopper key: ")), "")
        print("=" * 72)
        print(f"  Shopper app:  http://localhost:8000/?key={key}")
        print("  Seller page:  http://localhost:8000/seller   (sign in as seller@demo.test)")
        print(f"  MCP for your own agent:  http://localhost:8000/mcp/?key={key}")
        print("  Try: 'christmas socks, wool, under 40 euros, ships to Finland' -> a Sponsored row appears.")
        print("=" * 72)
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:  # Ctrl+C reaches them too; give them time to shut down cleanly (PGlite dislikes a hard kill)
            try:
                p.wait(timeout=8)
                continue
            except subprocess.TimeoutExpired:
                pass
            if WIN:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            else:
                p.terminate()


if __name__ == "__main__":
    main()
