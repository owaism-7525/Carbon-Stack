"""Database helpers. One short transaction per business step; never hold a transaction across an external call."""
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from . import config

DB_DIR = config.ROOT / "db"


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or config.DATABASE_URL, row_factory=dict_row)


@contextmanager
def tx(url: str | None = None):
    """Commit on success, roll back on any exception."""
    with connect(url) as conn:
        yield conn


def one(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def all_(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchall()


def init_schema(conn) -> None:
    """Create tables, enums, triggers and the state-machine function."""
    conn.execute((DB_DIR / "schema.sql").read_text())
    conn.execute((DB_DIR / "constraints.sql").read_text())


def truncate_all(conn) -> None:
    rows = all_(conn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'order_transitions'")
    names = ", ".join(f'"{r["tablename"]}"' for r in rows)
    conn.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
