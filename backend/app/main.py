"""One process: REST (/), MCP (/mcp), the Keenable webhook, and the scheduler.

Run:  cd backend && uv run uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import contextlib

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from . import config, db, scheduler
from .api import router
from .mcp_server import mcp


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    if config.SCHEDULER:
        scheduler.start()
    async with mcp.session_manager.run():
        yield
    scheduler.stop()


app = FastAPI(title="Arctic Express backend", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)
app.mount("/mcp", mcp.streamable_http_app())

UI = Path(__file__).resolve().parent.parent / "ui" / "index.html"


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    return FileResponse(UI, headers={"Cache-Control": "no-cache"})


@app.get("/seller", include_in_schema=False)
def seller_ui() -> FileResponse:
    return FileResponse(UI.with_name("seller.html"), headers={"Cache-Control": "no-cache"})
