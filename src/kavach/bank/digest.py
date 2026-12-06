"""The morning digest: yesterday's numbers, counted by code, with a short summary by the agent.

Cloud Scheduler calls POST /api/jobs/morning-digest at 9:00 India time, signed with a Google
identity token for the kavach-scheduler service account (scripts/schedule-digest.sh). Staff can
also make one from the Insights page with "Generate now".

The model proposes, code decides: insights.day_numbers counts everything, and the card shows those
numbers. The back-office agent only gets them as facts in its message and writes three or four
sentences about them. It reads nothing and decides nothing. If it is not configured or fails, the
digest keeps the numbers and has no summary.
"""

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta

import httpx

from kavach.alerts import rupees
from kavach.bank import assistant
from kavach.bank.store import INDIA, iso, now, row_dict
from kavach.config import Settings

log = logging.getLogger("kavach.digest")
AGENT_USER = "kavach-morning-digest"  # its own Agent Runtime sessions, apart from any staff member
AUDIENCE = "kavach-morning-digest"  # the identity token's audience, set on the Scheduler job


def yesterday(at: datetime | None = None) -> date:
    return (at or now()).astimezone(INDIA).date() - timedelta(days=1)


def facts(numbers: dict) -> str:
    """The numbers as plain lines for the agent: formatted here, so it never does arithmetic."""
    day = date.fromisoformat(numbers["day"])
    usual = numbers["same_weekday_average"]
    before = numbers["previous_day"]
    rate = numbers["false_alarm_rate"]
    lines = [
        f"Day: {day:%A} {day.day} {day:%B %Y}",
        f"Transfers flagged: {numbers['flagged']} (day before: {before['flagged']};"
        f" usual for a {day:%A}: {usual['flagged']:g})",
        f"Scams stopped: {numbers['scams_stopped']} (day before: {before['scams_stopped']};"
        f" usual: {usual['scams_stopped']:g})",
        f"Money protected: {rupees(numbers['money_protected'])} (day before:"
        f" {rupees(before['money_protected'])}; usual: {rupees(int(usual['money_protected']))})",
        f"Genuine customers cleared: {numbers['genuine_cleared']}",
        f"Genuine customers whose money was held, then released: "
        f"{'none' if not rate else f'{rate:.0%}'}",
    ]
    if numbers["median_decision_minutes"] is not None:
        lines.append(f"Median time to a decision: {numbers['median_decision_minutes']:g} minutes")
    if numbers["top_authority"]:
        lines.append(f"Most impersonated: {numbers['top_authority']}")
    if numbers["busiest_city"]:
        lines.append(f"Busiest city: {numbers['busiest_city']}")
    if numbers["busiest_hour"] is not None:
        hour = numbers["busiest_hour"]
        lines.append(f"Busiest hour: {hour:02d}:00 to {hour + 1:02d}:00")
    return "\n".join(lines)


PROMPT = """Write the Kavach morning digest for the fraud team.
Three or four short sentences of plain text: no heading, no list, no Markdown.
Say what happened, how it compares with the day before and with the usual for that weekday, and one
thing to watch today. Use only the facts below, exactly as written. Do not call any tool.

{facts}"""


async def summarise(settings: Settings, numbers: dict) -> str | None:
    """The agent's few sentences, or None when the agent is off or fails."""
    if not settings.back_office_agent:
        return None
    try:
        answer = await assistant.ask(
            settings.back_office_agent,
            user_id=AGENT_USER,
            message=PROMPT.format(facts=facts(numbers)),
            session_id=None,
            timeout=settings.back_office_agent_timeout_seconds,
        )
    except (assistant.AssistantError, httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("Morning digest summary unavailable: %s", type(exc).__name__)
        return None
    return answer["reply"][:1500]


def save(conn: sqlite3.Connection, numbers: dict, summary: str | None, created_by: str) -> dict:
    conn.execute(
        "INSERT OR REPLACE INTO digests (day, numbers, summary, created_by, created_at)"
        " VALUES (?,?,?,?,?)",
        (numbers["day"], json.dumps(numbers), summary, created_by, iso(now())),
    )
    return latest(conn)


def latest(conn: sqlite3.Connection) -> dict | None:
    row = row_dict(
        conn.execute("SELECT * FROM digests ORDER BY day DESC, created_at DESC LIMIT 1").fetchone()
    )
    if row:
        row["numbers"] = json.loads(row["numbers"])
    return row
