"""Synthetic history for Insights: about two years of closed Kavach cases across a made-up network.

The demo database only holds what happens during the demo, so charts by week, month and year would
be empty. This module fills a separate table, `history_cases`, with invented cases. Nothing else
reads that table: the case queue, the risk rules, the repeat-attempt lookups and the back-office
agent's case views never see these rows. The Insights page labels every chart "synthetic
history" (invariant 6: synthetic data only).

Every row is invented: branches are made-up "Demo Bank" branches in real cities; there are no
names, phone numbers or accounts. Each calendar day has its own seeded generator, so a day's cases
are the same whenever the table is rebuilt.

The shape is plausible, not real statistics. Volume grows as Kavach rolls out to more branches;
banking hours and weekdays are busier; there are festival-season and campaign surges. The mix of
impersonated authorities drifts (the "TRAI disconnection" script grows in 2026). Older customers
are flagged more often, and more of their checks turn out to be scams.
"""

import random
import sqlite3
from datetime import date, datetime, time, timedelta

from kavach.bank.store import INDIA, iso

DAYS = 730  # how far back the history goes

# Made-up branches in real cities: (branch, city, state code, weight). Andheri West is the demo
# staff's own branch.
BRANCHES = [
    ("Andheri West", "Mumbai", "MH", 9), ("Dadar", "Mumbai", "MH", 6),
    ("Kothrud", "Pune", "MH", 5), ("Dharampeth", "Nagpur", "MH", 3),
    ("Connaught Place", "New Delhi", "DL", 8), ("Dwarka", "New Delhi", "DL", 6),
    ("Sector 18", "Noida", "UP", 5), ("Hazratganj", "Lucknow", "UP", 4),
    ("Jayanagar", "Bengaluru", "KA", 7), ("Whitefield", "Bengaluru", "KA", 6),
    ("T. Nagar", "Chennai", "TN", 6), ("RS Puram", "Coimbatore", "TN", 3),
    ("Banjara Hills", "Hyderabad", "TS", 7), ("Kukatpally", "Hyderabad", "TS", 4),
    ("Dwaraka Nagar", "Visakhapatnam", "AP", 3), ("Salt Lake", "Kolkata", "WB", 5),
    ("Navrangpura", "Ahmedabad", "GJ", 5), ("Malviya Nagar", "Jaipur", "RJ", 4),
    ("MP Nagar", "Bhopal", "MP", 3), ("Vijay Nagar", "Indore", "MP", 3),
    ("Boring Road", "Patna", "BR", 3), ("Sector 17", "Chandigarh", "PB", 3),
    ("Edappally", "Kochi", "KL", 3), ("Saheed Nagar", "Bhubaneswar", "OD", 2),
    ("Dispur", "Guwahati", "AS", 2), ("Rajpur Road", "Dehradun", "UK", 2),
]  # fmt: skip

STATE_LANGUAGES = {
    "MH": ("mr", "hinglish"), "TN": ("ta",), "TS": ("te", "hinglish"), "AP": ("te",),
    "DL": ("hinglish", "hi"), "UP": ("hi", "hinglish"), "BR": ("hi",), "MP": ("hi",),
    "RJ": ("hi",), "UK": ("hi",), "PB": ("hinglish",),
}  # fmt: skip

# Who the scammer pretended to be, with a weight per year: the mix drifts over time.
AUTHORITIES = {
    "CBI": (26, 24), "Police": (22, 20), "Customs and courier": (18, 14),
    "TRAI and telecom": (8, 18), "Enforcement Directorate": (10, 9),
    "RBI and KYC": (10, 9), "Income Tax": (6, 6),
}  # fmt: skip

AGE_BANDS = ("18–39", "40–59", "60–69", "70+")
OUTCOMES = ("protected", "released", "cleared")


def _weighted(rng: random.Random, pairs) -> str:
    items, weights = zip(*pairs, strict=True)
    return rng.choices(items, weights=weights)[0]


def _daily_volume(day: date, start: date) -> float:
    """Expected flagged transfers on `day` across the network."""
    progress = (day - start).days / DAYS
    base = 4 + 9 * progress  # Kavach reaches more branches over two years
    weekday = (1.15, 1.1, 1.05, 1.05, 1.1, 0.8, 0.45)[day.weekday()]
    season = 1.3 if day.month in (10, 11) else 1.0  # festival season: big purchases, more scams
    if (day.month, day.year) == (3, 2026):
        season *= 1.6  # a "TRAI disconnection" calling campaign
    return base * weekday * season


def _hour(rng: random.Random, entry_point: str) -> int:
    if entry_point == "branch":
        return rng.choices(range(10, 17), weights=(6, 9, 10, 8, 9, 7, 4))[0]
    hours = range(7, 23)
    weights = (1, 2, 4, 7, 9, 10, 9, 8, 9, 8, 7, 5, 4, 3, 2, 1)  # daytime, when "officers" call
    return rng.choices(hours, weights=weights)[0]


def _case(rng: random.Random, day: date, year_index: int) -> tuple:
    branch, city, state, _ = rng.choices(BRANCHES, weights=[b[3] for b in BRANCHES])[0]
    entry_point = _weighted(rng, (("app", 45), ("upi", 35 + 5 * year_index), ("branch", 20)))
    if entry_point == "upi":
        kind = "upi"
        amount = rng.randrange(20_000, 1_00_000, 500)
    else:
        kind = (
            "fd_closure"
            if rng.random() < (0.7 if entry_point == "branch" else 0.55)
            else ("bank_transfer")
        )
        amount = int(min(max(rng.lognormvariate(13.3, 0.6), 2_00_000), 40_00_000)) // 1000 * 1000
    age_band = _weighted(rng, zip(AGE_BANDS, (14, 22, 32, 32), strict=True))
    scam_odds = {"18–39": 0.22, "40–59": 0.3, "60–69": 0.42, "70+": 0.5}[age_band]
    scam = rng.random() < scam_odds + (0.06 if kind == "fd_closure" else 0)
    if scam:
        outcome = "protected"
        authority = _weighted(rng, ((k, w[year_index]) for k, w in AUTHORITIES.items()))
        risk_level = "high" if rng.random() < 0.9 else "medium"
        minutes = round(rng.lognormvariate(2.2, 0.5), 1)  # a staff member confirms the hold
    else:
        authority = None
        released = rng.random() < 0.24  # a genuine customer whose money was held, then released
        outcome = "released" if released else "cleared"
        risk_level = "medium" if released else "low"
        minutes = round(rng.lognormvariate(3.0, 0.5) if released else rng.uniform(0.8, 2.5), 1)
    channel = "branch" if entry_point == "branch" else ("tap" if rng.random() < 0.22 else "voice")
    language = rng.choice(STATE_LANGUAGES.get(state, ("hinglish",)))
    at = datetime.combine(day, time(_hour(rng, entry_point), rng.randrange(60)), INDIA)
    return (
        iso(at), branch, city, state, entry_point, kind, amount, int(scam), outcome, authority,
        age_band, language, channel, risk_level, minutes,
    )  # fmt: skip


def cases_for(day: date, start: date) -> list[tuple]:
    """One day's invented cases, the same every time for the same day and start."""
    rng = random.Random(day.toordinal())  # noqa: S311 - invented demo data, not security
    year_index = 0 if day < start + timedelta(days=DAYS // 2) else 1
    lam = _daily_volume(day, start)
    count = max(0, round(rng.gauss(lam, lam**0.5)))
    return [_case(rng, day, year_index) for _ in range(count)]


def seed(conn: sqlite3.Connection, today: date | None = None) -> int:
    """Fill history_cases with the two years up to yesterday (India time). Returns the row count."""
    today = today or datetime.now(INDIA).date()
    start = today - timedelta(days=DAYS)
    rows = [row for n in range(DAYS) for row in cases_for(start + timedelta(days=n), start)]
    conn.execute("DELETE FROM history_cases")
    conn.executemany(
        "INSERT INTO history_cases (created_at, branch, city, state, entry_point, kind, amount,"
        " scam, outcome, authority, age_band, language, channel, risk_level, decision_minutes)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    return len(rows)
