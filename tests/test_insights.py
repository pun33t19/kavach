"""Insights and the morning digest: synthetic history, the counts, the digest and its job route.

Everything here reads and counts. The tests also check that the invented history never reaches the
case queue or the back-office agent, and that making a digest touches no transfer or case.
"""

import sqlite3
from datetime import date, datetime, timedelta

import pytest
from conftest import sign_in
from test_back_office import bearer
from test_protect import flagged

from kavach.bank import assistant, digest, history, insights, insights_api, protect, store
from kavach.bank.store import INDIA

SCHEDULER_SA = "kavach-scheduler@test-project.iam.gserviceaccount.com"
RUNTIME = "projects/p/locations/us-central1/reasoningEngines/123"


def rows(app, sql, *args):
    conn = sqlite3.connect(app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "insights.db")
    store.init_db(path, synthetic_history=False)
    return path


def add_case(conn, at: datetime, outcome="protected", amount=1_00_000, city="Mumbai", state="MH"):
    scam = outcome == "protected"
    conn.execute(
        "INSERT INTO history_cases (created_at, branch, city, state, entry_point, kind, amount,"
        " scam, outcome, authority, age_band, language, channel, risk_level, decision_minutes)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (at.isoformat(timespec="seconds"), "Dadar", city, state, "app", "fd_closure", amount,
         int(scam), outcome, "CBI" if scam else None, "70+", "hinglish", "voice",
         "high" if scam else "low", 5.0),
    )  # fmt: skip


def ist(y, m, d, hour=11, minute=0) -> datetime:
    return datetime(y, m, d, hour, minute, tzinfo=INDIA)


# --- synthetic history --------------------------------------------------------------------------


def test_history_is_the_same_every_time_and_ends_yesterday(db_path):
    start = date(2025, 1, 1)
    assert history.cases_for(date(2025, 6, 2), start) == history.cases_for(date(2025, 6, 2), start)
    today = date(2026, 12, 6)
    with store.connect(db_path) as conn:
        first = history.seed(conn, today=today)
        second = history.seed(conn, today=today)  # rebuilds rather than adding
        latest = conn.execute("SELECT MAX(created_at) FROM history_cases").fetchone()[0]
        count = conn.execute("SELECT COUNT(*) FROM history_cases").fetchone()[0]
    assert first == second == count > 3000
    assert datetime.fromisoformat(latest).date() == today - timedelta(days=1)


def test_history_holds_no_people(db_path):
    with store.connect(db_path) as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(history_cases)")}
    assert not columns & {"name", "phone", "email", "customer_id", "account", "mobile"}


def test_history_never_reaches_the_queue_or_the_agent(client_factory):
    client = client_factory(synthetic_history=True)
    staff = sign_in(client, "teller")
    assert rows(client.app, "SELECT COUNT(*) AS n FROM history_cases")[0]["n"] > 3000
    assert staff.get("/api/staff/cases").json() == []
    agent_digest = client.get("/api/agent/digest", headers=bearer()).json()
    assert agent_digest["cases_opened"] == 0


# --- the counts ---------------------------------------------------------------------------------


@pytest.mark.parametrize("period, buckets", [("weeks", 12), ("months", 12), ("years", 3)])
def test_every_chart_adds_up_to_the_same_total(client_factory, period, buckets):
    staff = sign_in(client_factory(synthetic_history=True), "manager")
    data = staff.get(f"/api/staff/insights?period={period}").json()
    flagged_total = data["totals"]["flagged"]
    assert data["synthetic_history"] is True
    assert len(data["series"]) == buckets
    assert sum(s["flagged"] for s in data["series"]) == flagged_total
    assert sum(data["outcomes"].values()) == flagged_total
    assert sum(data["entry_points"].values()) == flagged_total
    assert sum(map(sum, data["heatmap"]["counts"])) == flagged_total
    assert sum(s["cases"] for s in data["states"]) == flagged_total
    assert sum(a["flagged"] for a in data["age_bands"]) == flagged_total
    assert [k["key"] for k in data["kpis"]][0] == "money_protected"
    assert all(len(k["spark"]) == buckets for k in data["kpis"])


def test_insights_needs_staff_and_a_known_period(client, staff_client):
    assert client.get("/api/staff/insights").status_code == 401
    assert staff_client("teller").get("/api/staff/insights?period=days").status_code == 422


def test_live_cases_count_in_the_demo_branch(app, client, staff_client):
    flagged(client)
    data = staff_client("teller").get("/api/staff/insights").json()
    assert data["totals"]["flagged"] == 1
    assert data["series"][-1]["open"] == 1
    assert data["branches"][0]["name"] == insights.DEMO_BRANCH[0]


def test_kpis_compare_this_week_so_far_with_all_of_last_week(db_path):
    with store.connect(db_path) as conn:
        add_case(conn, ist(2026, 12, 1))  # Tuesday this week
        add_case(conn, ist(2026, 12, 1, 15))
        add_case(conn, ist(2026, 12, 2, 9))  # today: in the chart, not in the comparison
        add_case(conn, ist(2026, 11, 24))  # last week: Tuesday, Wednesday and Sunday all count
        add_case(conn, ist(2026, 11, 25))
        add_case(conn, ist(2026, 11, 29, 20))
        add_case(conn, ist(2026, 11, 17))  # the week before: only for Monday's comparison
        wednesday = insights.insights(conn, "weeks", at=ist(2026, 12, 2, 10))
        monday = insights.insights(conn, "weeks", at=ist(2026, 11, 30, 10))
    kpi = {k["key"]: k for k in wednesday["kpis"]}
    assert wednesday["comparison"] == {
        "current": "This week up to yesterday", "previous": "last week", "partial": True,
    }  # fmt: skip
    assert (kpi["scams_stopped"]["value"], kpi["scams_stopped"]["previous"]) == (2, 3)
    assert wednesday["series"][-1]["protected"] == 3
    assert wednesday["heatmap"]["counts"][1][11] == 3  # Tuesdays at 11:00
    # On a Monday nothing this week is complete, so last week is compared with the week before.
    kpi = {k["key"]: k for k in monday["kpis"]}
    assert monday["comparison"] == {
        "current": "Last week",
        "previous": "the week before",
        "partial": False,
    }
    assert (kpi["scams_stopped"]["value"], kpi["scams_stopped"]["previous"]) == (3, 1)


def test_day_numbers_compare_with_the_day_before_and_the_usual(db_path):
    with store.connect(db_path) as conn:
        add_case(conn, ist(2026, 12, 5), amount=2_00_000, city="Pune")
        add_case(conn, ist(2026, 12, 5, 12), outcome="cleared", city="Pune")
        add_case(conn, ist(2026, 12, 4))
        for weeks in (1, 2):  # two of the last four Saturdays had one case each
            add_case(conn, ist(2026, 12, 5) - timedelta(weeks=weeks))
        numbers = insights.day_numbers(conn, date(2026, 12, 5))
    assert numbers["day"] == "2026-12-05"
    assert (numbers["flagged"], numbers["scams_stopped"]) == (2, 1)
    assert numbers["money_protected"] == 2_00_000
    assert numbers["previous_day"]["flagged"] == 1
    assert numbers["same_weekday_average"]["flagged"] == 0.5
    assert (numbers["top_authority"], numbers["busiest_city"]) == ("CBI", "Pune")


# --- the morning digest -------------------------------------------------------------------------


def test_staff_make_a_digest_without_the_agent(app, client, staff_client):
    flagged(client)
    before = [tuple(r) for r in rows(app, "SELECT id, state FROM transfers")]
    manager = staff_client("manager")
    assert manager.get("/api/staff/digest").json() == {"digest": None}
    made = manager.post("/api/staff/digest").json()["digest"]
    assert made["summary"] is None  # no agent configured: the numbers alone
    assert made["numbers"]["day"] == digest.yesterday().isoformat()
    me = manager.get("/api/staff/me").json()
    assert made["created_by"] == me["name"]
    assert manager.get("/api/staff/digest").json()["digest"] == made
    audit = rows(app, "SELECT actor_id, action FROM audit_log ORDER BY id DESC")[0]
    assert (audit["actor_id"], audit["action"]) == (me["id"], "digest_made")
    # Counting and writing never touch money (invariant 1).
    assert [tuple(r) for r in rows(app, "SELECT id, state FROM transfers")] == before


def test_the_agent_only_words_numbers_that_code_counted(app, staff_client, monkeypatch):
    app.state.settings.back_office_agent = RUNTIME
    seen = {}

    async def fake_ask(runtime, *, user_id, message, session_id, timeout):
        seen.update(user_id=user_id, message=message, session_id=session_id)
        return {"session_id": "1", "reply": "A quiet Saturday.", "tools": []}

    monkeypatch.setattr(assistant, "ask", fake_ask)
    made = staff_client("teller").post("/api/staff/digest").json()["digest"]
    assert made["summary"] == "A quiet Saturday."
    assert seen["user_id"] == digest.AGENT_USER and seen["session_id"] is None
    assert "Money protected: ₹0" in seen["message"]
    assert "Do not call any tool" in seen["message"]


def test_an_agent_outage_keeps_the_numbers(app, staff_client, monkeypatch):
    app.state.settings.back_office_agent = RUNTIME

    async def down(*args, **kwargs):
        raise assistant.AssistantError("unavailable")

    monkeypatch.setattr(assistant, "ask", down)
    response = staff_client("teller").post("/api/staff/digest")
    assert response.status_code == 200
    assert response.json()["digest"]["summary"] is None


def test_facts_are_formatted_for_the_agent():
    numbers = {
        "day": "2026-12-05", "flagged": 9, "scams_stopped": 4, "money_protected": 24_30_500,
        "genuine_cleared": 5, "false_alarm_rate": 0.2, "median_decision_minutes": 2.2,
        "previous_day": {"flagged": 14, "scams_stopped": 7, "money_protected": 29_58_000},
        "same_weekday_average": {
            "flagged": 17.0, "scams_stopped": 6.5, "money_protected": 31_77_875.0,
        },
        "top_authority": "CBI", "busiest_city": "Mumbai", "busiest_hour": 13,
    }  # fmt: skip
    text = digest.facts(numbers)
    assert "Day: Saturday 5 December 2026" in text
    assert "Money protected: ₹24,30,500" in text
    assert "usual for a Saturday: 17)" in text
    assert "Genuine customers whose money was held, then released: 20%" in text
    assert "Busiest hour: 13:00 to 14:00" in text


# --- the Cloud Scheduler route ------------------------------------------------------------------


def scheduler_client(client_factory, monkeypatch, claims):
    seen = {}

    def fake_verify(token, audience):
        seen.update(token=token, audience=audience)
        if claims is None:
            raise ValueError("bad signature")
        return claims

    monkeypatch.setattr(insights_api, "_verify", fake_verify)
    return client_factory(scheduler_service_account=SCHEDULER_SA), seen


def test_the_job_route_is_off_until_configured(client):
    assert client.post("/api/jobs/morning-digest").status_code == 404


@pytest.mark.parametrize(
    "header, claims, status",
    [
        (None, {}, 401),
        ("Basic abc", {}, 401),
        ("Bearer bad", None, 401),
        ("Bearer t", {"email": "someone@example.com", "email_verified": True}, 403),
        ("Bearer t", {"email": SCHEDULER_SA, "email_verified": False}, 403),
    ],
)
def test_the_job_route_refuses_anyone_but_the_scheduler(
    client_factory, monkeypatch, header, claims, status
):
    client, _ = scheduler_client(client_factory, monkeypatch, claims)
    headers = {"Authorization": header} if header else {}
    assert client.post("/api/jobs/morning-digest", headers=headers).status_code == status
    assert rows(client.app, "SELECT COUNT(*) AS n FROM digests")[0]["n"] == 0


def test_the_scheduler_deletes_participants_on_a_quiet_day(client_factory, monkeypatch):
    """Nobody polls the app, so only the 9:00 job runs: it still deletes expired participants."""
    claims = {"email": SCHEDULER_SA, "email_verified": True}
    client, _ = scheduler_client(client_factory, monkeypatch, claims)
    with store.connect(client.app.state.settings.db_path) as conn:
        cid = protect.create_participant(
            conn,
            name="Asha Rao",
            phone="+919876500001",
            language="ta",
            age=67,
            contact_name="Ravi Rao",
            contact_phone="+919876500002",
            hours=0,  # already expired
        )
    assert client.get(f"/api/customers/{cid}").status_code == 200  # a read alone deletes nothing
    client.post("/api/jobs/morning-digest", headers={"Authorization": "Bearer t"})
    assert client.get(f"/api/customers/{cid}").status_code == 404


def test_the_scheduler_makes_the_digest(client_factory, monkeypatch):
    claims = {"email": SCHEDULER_SA, "email_verified": True}
    client, seen = scheduler_client(client_factory, monkeypatch, claims)
    response = client.post("/api/jobs/morning-digest", headers={"Authorization": "Bearer t"})
    assert response.status_code == 200
    assert seen == {"token": "t", "audience": digest.AUDIENCE}
    assert response.json()["digest"]["created_by"] == "Cloud Scheduler"
    audit = rows(client.app, "SELECT actor_type, actor_id, action FROM audit_log ORDER BY id DESC")
    assert tuple(audit[0]) == ("system", "scheduler", "digest_made")
