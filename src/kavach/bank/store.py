"""SQLite storage for the mock core banking system: schema, seed data and small query helpers.

All money is whole rupees (int). All timestamps are UTC ISO-8601 strings.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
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
    trusted_contact_language TEXT,
    email TEXT,                          -- participants only, optional
    trusted_contact_email TEXT,          -- participants only, optional
    relation_to_contact TEXT,            -- participants only, optional: alerts.RELATIONS key
    participant INTEGER NOT NULL DEFAULT 0, -- 1 = a real person who joined the demo (invariant 6)
    expires_at TEXT                      -- participants are deleted after this time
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
CREATE TABLE IF NOT EXISTS upi_ids (   -- decline-and-verify: a UPI ID's standing for one customer
    customer_id TEXT NOT NULL REFERENCES customers(id),
    upi_id TEXT NOT NULL,
    state TEXT NOT NULL,                 -- review (declined, check not passed) | verified | blocked
    case_id TEXT,                        -- the case that put it under review
    updated_at TEXT NOT NULL,
    PRIMARY KEY (customer_id, upi_id)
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
CREATE TABLE IF NOT EXISTS staff (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL,                  -- teller | branch_manager | fraud_ops
    branch TEXT NOT NULL,
    password_hash TEXT                   -- NULL = sign-in disabled
);
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    transfer_id TEXT NOT NULL UNIQUE REFERENCES transfers(id),
    state TEXT NOT NULL,                 -- open | hold_confirmed | released | protected | cleared
                                         -- | clear_pending_ack
    priority INTEGER NOT NULL DEFAULT 0, -- 1 = the customer signalled pressure (fraud ops first)
    no_answer INTEGER NOT NULL DEFAULT 0, -- 1 = the bank call went unanswered after all retries
    teller_on_call INTEGER NOT NULL DEFAULT 0, -- 1 = teller saw the customer on a phone call
    release_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor_type TEXT NOT NULL,            -- staff | system
    actor_id TEXT NOT NULL,              -- staff id, or the system component (e.g. risk_rules)
    actor_name TEXT NOT NULL,
    actor_role TEXT,
    action TEXT NOT NULL,                -- case_opened | signed_in | hold_confirmed | hold_released
    case_id TEXT,
    detail TEXT NOT NULL DEFAULT '{}'    -- JSON
);
CREATE TABLE IF NOT EXISTS used_tokens (
    token_id TEXT PRIMARY KEY,           -- confirmation tokens are single use
    used_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    label TEXT NOT NULL,                 -- "iPhone", "Android" or "Computer"
    push_subscription TEXT,              -- JSON from PushManager.subscribe(); NULL = alerts off
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_codes (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    code_hash TEXT NOT NULL,             -- HMAC of the code; the code itself is never stored
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
-- Simulated SMS. A real bank sends through a DLT-registered SMS sender.
CREATE TABLE IF NOT EXISTS sms_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL,
    to_phone TEXT NOT NULL,
    body TEXT NOT NULL,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    transfer_id TEXT NOT NULL REFERENCES transfers(id),
    state TEXT NOT NULL,                 -- ringing | answered | declined | missed | busy | ended
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (     -- WhatsApp messages sent by staff (and registration codes)
    id TEXT PRIMARY KEY,
    case_id TEXT,
    customer_id TEXT,
    kind TEXT NOT NULL,                  -- trusted_contact | packet | registration_code
    to_masked TEXT NOT NULL,             -- the number is never stored in full here
    provider TEXT NOT NULL,              -- twilio | outbox
    provider_id TEXT,                    -- Twilio message SID
    status TEXT NOT NULL,                -- queued | sent | delivered | read | failed | undelivered
    error TEXT,
    body TEXT NOT NULL,
    sent_by TEXT,                        -- staff id, or "system" for registration codes
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checks (     -- one Kavach check; never audio, never the full transcript
    id TEXT PRIMARY KEY,
    transfer_id TEXT NOT NULL REFERENCES transfers(id),
    call_id TEXT,
    channel TEXT NOT NULL,               -- voice | tap | pause_answer | branch
    state TEXT NOT NULL,                 -- consent | in_progress | cleared | clear_pending_ack
                                         -- | escalated | declined_consent
    consent TEXT,                        -- yes | no
    reason TEXT,                         -- why it ended this way (e.g. risk_high, timeout)
    assessment TEXT,                     -- JSON RiskAssessment: signals + short quotes only
    latency_ms TEXT NOT NULL DEFAULT '[]',  -- per turn, measured on the phone
    safety_flags TEXT NOT NULL DEFAULT '[]', -- code-made, e.g. Model Armor blocked an injection
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- One open closure per FD, enforced by the database so two at once cannot both be created.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_fd_closure ON transfers(fd_id)
    WHERE kind = 'fd_closure' AND state IN ('cooling_off', 'declined_pending_verify', 'held');
-- One running check per transfer, enforced by the database so two at once cannot both start.
-- The pause-screen YES record is exempt: escalating is always allowed.
CREATE UNIQUE INDEX IF NOT EXISTS one_running_check ON checks(transfer_id)
    WHERE state IN ('consent', 'in_progress') AND channel != 'pause_answer';
CREATE TABLE IF NOT EXISTS statement_history (  -- synthetic past entries for the statement only
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    at TEXT NOT NULL,
    title TEXT NOT NULL,
    channel TEXT NOT NULL,               -- UPI | Bank transfer | Credit | Interest
    amount INTEGER NOT NULL              -- paise-free rupees: + money in, - money out
);
CREATE TABLE IF NOT EXISTS history_cases (  -- synthetic past cases for Insights only (history.py)
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,            -- India time, ISO
    branch TEXT NOT NULL, city TEXT NOT NULL, state TEXT NOT NULL,  -- state: 2-letter code
    entry_point TEXT NOT NULL, kind TEXT NOT NULL, amount INTEGER NOT NULL,
    scam INTEGER NOT NULL,               -- 1 = it was a scam (and Kavach stopped it)
    outcome TEXT NOT NULL,               -- protected | released | cleared
    authority TEXT,                      -- who the scammer pretended to be (scams only)
    age_band TEXT NOT NULL, language TEXT NOT NULL, channel TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    decision_minutes REAL NOT NULL       -- flag to final decision
);
CREATE INDEX IF NOT EXISTS history_cases_at ON history_cases(created_at);
CREATE TABLE IF NOT EXISTS digests (     -- morning digest: numbers from code, words from the agent
    day TEXT PRIMARY KEY,                -- the India date it covers
    numbers TEXT NOT NULL,               -- JSON, computed by insights.day_numbers
    summary TEXT,                        -- the back-office agent's words; NULL if unavailable
    created_by TEXT NOT NULL,            -- "Cloud Scheduler" or the staff member's name
    created_at TEXT NOT NULL
);
"""


INDIA = timezone(timedelta(hours=5, minutes=30), "IST")  # no daylight saving; no tz data needed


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


def init_db(
    db_path: str, staff_password_hash: str | None = None, *, synthetic_history: bool = True
) -> None:
    """Create tables, seed synthetic data once, and set the demo staff password (if configured)."""
    with connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        # Databases made before these columns existed (CREATE TABLE IF NOT EXISTS skips them).
        columns = {r[1] for r in conn.execute("PRAGMA table_info(customers)")}
        for column in ("email", "trusted_contact_email", "relation_to_contact"):
            if column not in columns:
                conn.execute(f"ALTER TABLE customers ADD COLUMN {column} TEXT")
        if "teller_on_call" not in {r[1] for r in conn.execute("PRAGMA table_info(cases)")}:
            conn.execute("ALTER TABLE cases ADD COLUMN teller_on_call INTEGER NOT NULL DEFAULT 0")
        if "safety_flags" not in {r[1] for r in conn.execute("PRAGMA table_info(checks)")}:
            conn.execute("ALTER TABLE checks ADD COLUMN safety_flags TEXT NOT NULL DEFAULT '[]'")
        if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
            _seed(conn)
        if conn.execute("SELECT COUNT(*) FROM staff").fetchone()[0] == 0:
            conn.executemany("INSERT INTO staff VALUES (?,?,?,?,?,NULL)", SEED_STAFF)
        empty = conn.execute("SELECT COUNT(*) FROM history_cases").fetchone()[0] == 0
        if synthetic_history and empty:
            from kavach.bank import history  # imports this module

            history.seed(conn)
        conn.execute("UPDATE staff SET password_hash=?", (staff_password_hash,))


def reset_db(
    db_path: str, staff_password_hash: str | None = None, *, synthetic_history: bool = True
) -> None:
    """Drop everything and reseed. Demo mode only."""
    with connect(db_path) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in tables:
            if table.startswith("sqlite_"):  # internal (e.g. sqlite_sequence); cannot be dropped
                continue
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')  # noqa: S608 - names come from sqlite_master
    init_db(db_path, staff_password_hash, synthetic_history=synthetic_history)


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

# Synthetic staff. All share one demo password from KAVACH_DEMO_STAFF_PASSWORD; it never lives in
# the repo. In production, staff would sign in through the bank's own single sign-on instead.
SEED_STAFF = [
    # id, username, name, role, branch
    ("S001", "teller", "Meera Iyer", "teller", "Andheri West branch"),
    ("S002", "manager", "Arjun Mehta", "branch_manager", "Andheri West branch"),
    ("S003", "fraudops", "Farah Khan", "fraud_ops", "Fraud operations desk"),
]

SEED_MONEY = {
    # customer: (savings balance, [FD principals])
    "C001": (1_20_000, [8_00_000]),
    "C002": (90_000, [6_00_000]),
    "C003": (2_50_000, [5_00_000]),
    "C004": (60_000, [4_00_000]),
    "C005": (3_00_000, [2_00_000]),
}


# Known UPI IDs each demo customer has paid for a long time (family member, everyday shop).
SEED_UPI_IDS = {
    "C001": [("Rohit Sharma (son)", "rohit.sharma@okdemo"), ("Raju milk", "raju.milk@okdemo")],
    "C002": [("Priya (daughter)", "priya.lakshmi@okdemo"), ("Anna stores", "anna.stores@okdemo")],
    "C003": [("Kiran Reddy (son)", "kiran.reddy@okdemo"), ("Sai kirana", "sai.kirana@okdemo")],
    "C004": [("Anil Patil (son)", "anil.patil@okdemo"), ("Ganesh dairy", "ganesh.dairy@okdemo")],
    "C005": [("Neha Verma (spouse)", "neha.verma@okdemo"), ("City grocery", "city.grocery@okdemo")],
}


# A few weeks of everyday account life, so a fresh customer's statement reads like a real one.
# Display only: kept apart from `transfers`, so no rule ever counts these, and balances stay as
# seeded. Each row: days ago, hour, title, channel, amount (+ in, - out).
def _history_rows(shop: str, family: str, income: tuple[str, int]) -> list[tuple]:
    return [
        (1, 18, f"To {shop}", "UPI", -640),
        (3, 11, "Electricity board", "Bank transfer", -2_340),
        (5, 9, f"From {family}", "UPI", 3_000),
        (8, 10, income[0], "Credit", income[1]),
        (12, 17, f"To {shop}", "UPI", -1_180),
        (16, 13, "Mobile recharge", "UPI", -299),
        (21, 12, "FD interest", "Interest", 4_800),
        (27, 19, f"To {shop}", "UPI", -920),
    ]


def seed_statement_history(
    conn: sqlite3.Connection, customer_id: str, *, shop: str, family: str, age: int
) -> None:
    income = ("Pension credit", 38_000) if age >= 60 else ("Salary credit", 1_10_000)
    today = now().astimezone(INDIA).replace(minute=5, second=0, microsecond=0)
    for i, (days, hour, title, channel, amount) in enumerate(
        _history_rows(shop, family, income), start=1
    ):
        at = (today - timedelta(days=days)).replace(hour=hour).astimezone(UTC)  # hour in IST
        conn.execute(
            "INSERT INTO statement_history VALUES (?,?,?,?,?,?)",
            (f"H-{customer_id}-{i}", customer_id, iso(at), title, channel, amount),
        )


def _seed(conn: sqlite3.Connection) -> None:
    long_ago = iso(now() - timedelta(days=400))
    for row in SEED_CUSTOMERS:
        conn.execute(
            "INSERT INTO customers (id, name, age, language, phone, usual_max_transfer,"
            " trusted_contact_name, trusted_contact_relation, trusted_contact_phone,"
            " trusted_contact_language) VALUES (?,?,?,?,?,?,?,?,?,?)",
            row,
        )
        cid = row[0]
        balance, fds = SEED_MONEY[cid]
        conn.execute("INSERT INTO accounts VALUES (?,?,?)", (f"A{cid[1:]}", cid, balance))
        for i, principal in enumerate(fds, start=1):
            conn.execute(
                "INSERT INTO fds (id, customer_id, principal) VALUES (?,?,?)",
                (f"FD{cid[1:]}-{i}", cid, principal),
            )
        # Every customer has one long-standing bank payee and long-standing UPI IDs (paid for over
        # a year, so never "new"). @okdemo is a made-up handle: no real person's UPI ID.
        conn.execute(
            "INSERT INTO payees VALUES (?,?,?,?,?,?)",
            (f"P{cid[1:]}-1", cid, "Electricity board", "bank", "XXXX0001 / SBIN0000001", long_ago),
        )
        for i, (name, upi_id) in enumerate(SEED_UPI_IDS[cid], start=2):
            conn.execute(
                "INSERT INTO payees VALUES (?,?,?,?,?,?)",
                (f"P{cid[1:]}-{i}", cid, name, "upi", upi_id, long_ago),
            )
        (family, _), (shop, _) = SEED_UPI_IDS[cid]
        seed_statement_history(conn, cid, shop=shop, family=family, age=row[2])


def row_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    if "flagged_rules" in data:
        data["flagged_rules"] = json.loads(data["flagged_rules"])
    if "detail" in data:
        data["detail"] = json.loads(data["detail"])
    return data
