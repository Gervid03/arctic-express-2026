"""SQLite (one file, WAL), plain SQL. A short-lived connection per unit of work, safe across threads."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config

_SCHEMA = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init() -> None:
    with tx() as c:
        c.executescript(_SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
        if "meta_json" not in cols:  # databases created before questions were stored per message
            c.execute("ALTER TABLE messages ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
        if "category" not in {r[1] for r in c.execute("PRAGMA table_info(projects)")}:
            c.execute("ALTER TABLE projects ADD COLUMN category TEXT")
        from . import fx  # prices stored in another currency before everything became euros
        fx.migrate(c)


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    c = _connect()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    """Row → dict, decoding *_json columns."""
    if r is None:
        return None
    d = dict(r)
    for k in list(d):
        if k.endswith("_json") and isinstance(d[k], str):
            try:
                d[k[:-5]] = json.loads(d[k])
            except ValueError:
                d[k[:-5]] = None
            del d[k]
    return d


def all_(sql: str, *args: Any) -> list[dict[str, Any]]:
    with tx() as c:
        return [row(r) for r in c.execute(sql, args).fetchall()]  # type: ignore[misc]


def one(sql: str, *args: Any) -> dict[str, Any] | None:
    with tx() as c:
        return row(c.execute(sql, args).fetchone())


def ex(sql: str, *args: Any) -> int:
    """Execute; returns lastrowid."""
    with tx() as c:
        return c.execute(sql, args).lastrowid or 0


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True)
