"""SQLite storage for the mock core banking system: schema, seed data and small query helpers.

All money is whole rupees (int). All timestamps are UTC ISO-8601 strings.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    age INTEGER NOT NULL,
    language TEXT NOT NULL,              -- hi | hinglish | ta | te | mr
    phone TEXT NOT NULL,
    usual_max_transfer INTEGER NOT NULL, -- largest transfer in the last 12 months
    trusted_contact_name TEXT,
    trusted_contact_relation TEXT,
    trusted_contact_phone TEXT,
    trusted_contact_language TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    balance INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS fds (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    principal INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'  -- active | closed
);
CREATE TABLE IF NOT EXISTS payees (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL,                  -- bank | upi
    identifier TEXT NOT NULL,            -- account number / IFSC, or UPI ID
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    entry_point TEXT NOT NULL,           -- app | branch | upi
    kind TEXT NOT NULL,                  -- fd_closure | bank_transfer | upi
    amount INTEGER NOT NULL,
    payee_id TEXT REFERENCES payees(id),
    fd_id TEXT REFERENCES fds(id),
    state TEXT NOT NULL,                 -- see GLOSSARY.md and the spec's state machine
    flagged_rules TEXT NOT NULL DEFAULT '[]',
    pause_answer TEXT,                   -- yes | no (pause screen question)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


@contextmanager
def connect(db_path: str) -> Iterator[sqlite3.Connection]:
    """One short-lived connection per unit of work; commits on success, rolls back on error."""
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str) -> None:
    with connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
            _seed(conn)


def reset_db(db_path: str) -> None:
    """Drop everything and reseed. Demo mode only."""
    with connect(db_path) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in tables:
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')  # noqa: S608 - names come from sqlite_master
    init_db(db_path)


# Synthetic customers only. Phone numbers are placeholders; real WhatsApp test numbers for trusted
# contacts come from configuration in ticket 08.
# fmt: off
SEED_CUSTOMERS = [
    # id, name, age, language, phone, usual_max, contact name, relation, contact phone, contact lang
    ("C001", "Mr. S. Sharma", 71, "hinglish", "+91-90000-00001", 40_000,
     "Rohit Sharma", "son", "+91-90000-10001", "hinglish"),
    ("C002", "Mrs. K. Lakshmi", 66, "ta", "+91-90000-00002", 50_000,
     "Priya", "daughter", "+91-90000-10002", "ta"),
    ("C003", "Mr. R. Reddy", 64, "te", "+91-90000-00003", 60_000,
     "Kiran Reddy", "son", "+91-90000-10003", "te"),
    ("C004", "Mrs. S. Patil", 69, "mr", "+91-90000-00004", 30_000,
     "Anil Patil", "son", "+91-90000-10004", "mr"),
    ("C005", "Mr. A. Verma", 35, "hi", "+91-90000-00005", 2_00_000,
     "Neha Verma", "spouse", "+91-90000-10005", "hi"),
]
# fmt: on

SEED_MONEY = {
    # customer: (savings balance, [FD principals])
    "C001": (1_20_000, [8_00_000]),
    "C002": (90_000, [6_00_000]),
    "C003": (2_50_000, [5_00_000]),
    "C004": (60_000, [4_00_000]),
    "C005": (3_00_000, [2_00_000]),
}


def _seed(conn: sqlite3.Connection) -> None:
    long_ago = iso(now() - timedelta(days=400))
    for row in SEED_CUSTOMERS:
        conn.execute("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?)", row)
        cid = row[0]
        balance, fds = SEED_MONEY[cid]
        conn.execute("INSERT INTO accounts VALUES (?,?,?)", (f"A{cid[1:]}", cid, balance))
        for i, principal in enumerate(fds, start=1):
            conn.execute(
                "INSERT INTO fds (id, customer_id, principal) VALUES (?,?,?)",
                (f"FD{cid[1:]}-{i}", cid, principal),
            )
        # Every customer has one long-standing bank payee and one long-standing UPI ID.
        conn.execute(
            "INSERT INTO payees VALUES (?,?,?,?,?,?)",
            (f"P{cid[1:]}-1", cid, "Electricity board", "bank", "XXXX0001 / SBIN0000001", long_ago),
        )
        conn.execute(
            "INSERT INTO payees VALUES (?,?,?,?,?,?)",
            (f"P{cid[1:]}-2", cid, "Local grocery", "upi", f"grocer{cid[1:]}@okbank", long_ago),
        )


def row_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    if "flagged_rules" in data:
        data["flagged_rules"] = json.loads(data["flagged_rules"])
    return data
