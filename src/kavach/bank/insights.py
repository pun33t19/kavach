"""Insights: Kavach's numbers by week, month or year, for the staff dashboard and morning digest.

Code counts every number here; no model is involved. Two sources are combined:
- history_cases: about two years of synthetic past cases (history.py), labelled on the page;
- the live tables: this demo's own cases, joined to their transfers, counted at the demo branch.

Times are bucketed in India time. A period that is not over yet is compared with the same days of
the previous one (this week up to yesterday against last week's same days), so a Tuesday never
looks like a collapse against a whole week.

Nothing here names a customer: the output is counts, amounts, branches and cities.
"""

import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from kavach.bank import history
from kavach.bank.store import INDIA, now

PERIODS = ("weeks", "months", "years")
WEEKS, MONTHS = 12, 12
DEMO_BRANCH = ("Andheri West", "Mumbai", "MH")  # the demo staff's branch: live cases count here
LIVE_OUTCOME = {"open": "open", "hold_confirmed": "held", "protected": "protected",
                "released": "released", "cleared": "cleared"}  # fmt: skip
OUTCOMES = ("protected", "held", "released", "cleared", "open")
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
STATES = {
    "JK": "Jammu and Kashmir", "LA": "Ladakh", "PB": "Punjab", "HP": "Himachal Pradesh",
    "UK": "Uttarakhand", "RJ": "Rajasthan", "HR": "Haryana", "DL": "Delhi", "UP": "Uttar Pradesh",
    "BR": "Bihar", "SK": "Sikkim", "AS": "Assam", "AR": "Arunachal Pradesh", "GJ": "Gujarat",
    "MP": "Madhya Pradesh", "CT": "Chhattisgarh", "JH": "Jharkhand", "WB": "West Bengal",
    "ML": "Meghalaya", "NL": "Nagaland", "MH": "Maharashtra", "TS": "Telangana", "OD": "Odisha",
    "TR": "Tripura", "MZ": "Mizoram", "MN": "Manipur", "GA": "Goa", "KA": "Karnataka",
    "AP": "Andhra Pradesh", "KL": "Kerala", "TN": "Tamil Nadu",
}  # fmt: skip


def _age_band(age: int) -> str:
    return "18–39" if age < 40 else "40–59" if age < 60 else "60–69" if age < 70 else "70+"


def _rows(conn: sqlite3.Connection, since: datetime) -> list[dict]:
    """Every case since `since`, history and live, in one shape. `at` is India time."""
    rows = []
    for r in conn.execute(
        "SELECT * FROM history_cases WHERE created_at >= ?",
        (since.astimezone(INDIA).isoformat(timespec="seconds"),),
    ):
        row = dict(r)
        row["at"] = datetime.fromisoformat(row["created_at"])
        rows.append(row)
    live = conn.execute(
        "SELECT c.created_at, c.state, t.entry_point, t.kind, t.amount, cu.age, cu.language"
        " FROM cases c JOIN transfers t ON t.id = c.transfer_id"
        " JOIN customers cu ON cu.id = t.customer_id WHERE c.created_at >= ?",
        (since.astimezone(now().tzinfo).isoformat(timespec="seconds"),),
    )
    for r in live:
        outcome = LIVE_OUTCOME.get(r["state"], "open")
        rows.append(
            {
                "at": datetime.fromisoformat(r["created_at"]).astimezone(INDIA),
                "branch": DEMO_BRANCH[0], "city": DEMO_BRANCH[1], "state": DEMO_BRANCH[2],
                "entry_point": r["entry_point"], "kind": r["kind"], "amount": r["amount"],
                "scam": {"protected": 1, "held": 1, "released": 0, "cleared": 0}.get(outcome),
                "outcome": outcome, "authority": None, "age_band": _age_band(r["age"]),
                "language": r["language"],
                "channel": "branch" if r["entry_point"] == "branch" else "voice",
                "decision_minutes": None,
            }
        )  # fmt: skip
    return rows


# --- periods ----------------------------------------------------------------------------------


def _month_start(d: date, back: int = 0) -> date:
    months = d.year * 12 + d.month - 1 - back
    return date(months // 12, months % 12 + 1, 1)


def _buckets(period: str, today: date, first: date) -> list[tuple[str, date, date]]:
    """(label, first day, day after the last) for each bucket, oldest first."""
    if period == "weeks":
        monday = today - timedelta(days=today.weekday())
        starts = [monday - timedelta(weeks=n) for n in range(WEEKS - 1, -1, -1)]
        return [(f"{s.day} {s:%b}", s, s + timedelta(weeks=1)) for s in starts]
    if period == "months":
        starts = [_month_start(today, n) for n in range(MONTHS - 1, -1, -1)]
        return [(f"{s:%b %y}", s, _month_start(s, -1)) for s in starts]
    return [(str(y), date(y, 1, 1), date(y + 1, 1, 1)) for y in range(first.year, today.year + 1)]


def _at(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=INDIA)


# --- measures ---------------------------------------------------------------------------------


def _stopped(row: dict) -> bool:
    return row["outcome"] in ("protected", "held")


def measures(rows: list[dict]) -> dict:
    """The headline numbers for a set of cases."""
    stopped = [r for r in rows if _stopped(r)]
    genuine = [r for r in rows if r["outcome"] in ("cleared", "released")]
    released = sum(1 for r in genuine if r["outcome"] == "released")
    minutes = [r["decision_minutes"] for r in rows if r["decision_minutes"] is not None]
    return {
        "flagged": len(rows),
        "scams_stopped": len(stopped),
        "money_protected": sum(r["amount"] for r in stopped),
        "genuine_cleared": len(genuine),
        "false_alarm_rate": round(released / len(genuine), 3) if genuine else None,
        "median_decision_minutes": round(statistics.median(minutes), 1) if minutes else None,
    }


KPIS = (  # key, label, whether a rise is good
    ("money_protected", "Money protected", True),
    ("scams_stopped", "Scams stopped", True),
    ("flagged", "Transfers flagged", None),
    ("genuine_cleared", "Genuine customers cleared", True),
    ("false_alarm_rate", "Genuine customers held", False),
    ("median_decision_minutes", "Median time to a decision", False),
)


def insights(conn: sqlite3.Connection, period: str, at: datetime | None = None) -> dict:
    """Everything the Insights page draws, for the last 12 weeks, 12 months, or every year."""
    if period not in PERIODS:
        raise ValueError(f"period must be one of {PERIODS}")
    moment = (at or now()).astimezone(INDIA)
    today = moment.date()
    first = today - timedelta(days=history.DAYS)
    buckets = _buckets(period, today, first)
    rows = [r for r in _rows(conn, _at(buckets[0][1])) if r["at"] <= moment]

    per_bucket = [[] for _ in buckets]
    for row in rows:
        d = row["at"].date()
        for i, (_, start, end) in enumerate(buckets):
            if start <= d < end:
                per_bucket[i].append(row)
                break
    series = []
    for (label, start, _), cases in zip(buckets, per_bucket, strict=True):
        outcomes = Counter(r["outcome"] for r in cases)
        counts = {o: outcomes.get(o, 0) for o in OUTCOMES}
        series.append({"label": label, "start": start.isoformat(), **measures(cases), **counts})

    # KPIs: this period up to yesterday against ALL of the last period (the learner's choice).
    # Today is left out because it is still running. Counts and money then show as a share of last
    # period's total; rates and medians compare directly. On a period's first day nothing is
    # complete yet, so the last whole period is compared with the whole one before it.
    word = {"weeks": "week", "months": "month", "years": "year"}[period]

    def before(start: date) -> date:  # the start of the period before the one starting at `start`
        if period == "weeks":
            return start - timedelta(weeks=1)
        if period == "months":
            return _month_start(start, 1)
        return start.replace(year=start.year - 1)

    current_start = buckets[-1][1]
    partial = today > current_start
    if partial:
        span = (current_start, today)
        comparison = {"current": f"This {word} up to yesterday", "previous": f"last {word}"}
    else:
        span = (before(current_start), current_start)
        comparison = {"current": f"Last {word}", "previous": f"the {word} before"}
    comparison["partial"] = partial
    earlier_start, earlier_end = before(span[0]), span[0]
    pool = _rows(conn, _at(earlier_start))

    def within(a: date, b: date) -> list[dict]:
        return [r for r in pool if a <= r["at"].date() < b]

    current, previous = measures(within(*span)), measures(within(earlier_start, earlier_end))
    kpis = [
        {"key": key, "label": label, "rise_is_good": good, "value": current[key],
         "previous": previous[key], "spark": [s[key] for s in series]}
        for key, label, good in KPIS
    ]  # fmt: skip

    heat = [[0] * 24 for _ in DAYS]
    for row in rows:
        heat[row["at"].weekday()][row["at"].hour] += 1

    def ranking(key) -> list[dict]:
        groups = defaultdict(list)
        for row in rows:
            groups[key(row)].append(row)
        ranked = [
            {"name": name[0], "city": name[1], "state": name[2], "cases": len(cases),
             "scams_stopped": sum(1 for r in cases if _stopped(r)),
             "money_protected": sum(r["amount"] for r in cases if _stopped(r))}
            for name, cases in groups.items()
        ]  # fmt: skip
        return sorted(ranked, key=lambda g: (-g["cases"], g["name"]))[:10]

    states = defaultdict(lambda: {"cases": 0, "scams_stopped": 0, "money_protected": 0})
    for row in rows:
        s = states[row["state"]]
        s["cases"] += 1
        if _stopped(row):
            s["scams_stopped"] += 1
            s["money_protected"] += row["amount"]
    authorities = Counter(r["authority"] for r in rows if r["authority"])
    ages = {band: {"flagged": 0, "scams_stopped": 0} for band in history.AGE_BANDS}
    for row in rows:
        ages[row["age_band"]]["flagged"] += 1
        ages[row["age_band"]]["scams_stopped"] += int(_stopped(row))
    return {
        "period": period,
        "synthetic_history": True,
        "range": {"from": max(buckets[0][1], first).isoformat(), "to": today.isoformat()},
        "comparison": comparison,
        "series": series,
        "kpis": kpis,
        "totals": measures(rows),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "entry_points": dict(Counter(r["entry_point"] for r in rows)),
        "channels": dict(Counter(r["channel"] for r in rows)),
        "authorities": [{"name": n, "count": c} for n, c in authorities.most_common()],
        "age_bands": [{"band": b, **v} for b, v in ages.items()],
        "heatmap": {"days": list(DAYS), "counts": heat},
        "states": [
            {"code": code, "name": STATES.get(code, code), **v}
            for code, v in sorted(states.items(), key=lambda kv: -kv[1]["cases"])
        ],
        "branches": ranking(lambda r: (r["branch"], r["city"], r["state"])),
        "cities": ranking(lambda r: (r["city"], r["city"], r["state"])),
    }


# --- the morning digest's numbers ----------------------------------------------------------------


def day_numbers(conn: sqlite3.Connection, day: date) -> dict:
    """One India day's numbers, with yesterday and the same weekday's 4-week average to compare."""
    start = _at(day - timedelta(weeks=4))
    rows = [r for r in _rows(conn, start) if r["at"] < _at(day + timedelta(days=1))]
    on = defaultdict(list)
    for row in rows:
        on[row["at"].date()].append(row)
    cases = on[day]
    numbers = measures(cases)
    same_weekday = [measures(on[day - timedelta(weeks=n)]) for n in range(1, 5)]
    stopped = [r for r in cases if _stopped(r)]
    authority = Counter(r["authority"] for r in stopped if r["authority"]).most_common(1)
    city = Counter(r["city"] for r in cases).most_common(1)
    hour = Counter(r["at"].hour for r in cases).most_common(1)
    return {
        "day": day.isoformat(),
        **numbers,
        "previous_day": measures(on[day - timedelta(days=1)]),
        "same_weekday_average": {
            key: round(sum(m[key] for m in same_weekday) / 4, 1)
            for key in ("flagged", "scams_stopped", "money_protected")
        },
        "top_authority": authority[0][0] if authority else None,
        "busiest_city": city[0][0] if city else None,
        "busiest_hour": hour[0][0] if hour else None,
        "synthetic_history": True,
    }
