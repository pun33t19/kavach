"""Kavach back-office agent (ticket 12): the fraud team's read-only assistant.

Deployed to Agent Runtime with scripts/deploy-agent.sh; staff ask it through Ask Kavach in the
staff console, and it writes the morning digest's summary. It answers questions such as "show
today's Kavach holds" by calling
the Kavach app's read-only agent API (/api/agent). It has four tools and every one only reads:
there is no tool that holds, releases or moves money, and the credential it carries is refused by
every route that could (invariant 1). Staff act in the Kavach staff console.

Settings (environment variables, set by the deploy script):
  KAVACH_API_URL            the Kavach app, e.g. https://kavach-app-123.asia-south1.run.app
  KAVACH_AGENT_TOKEN        the agent credential: mounted from Secret Manager (kavach-agent-token)
                            when deployed; for a local run, mint one with kavach-agent-token
  KAVACH_AGENT_MODEL        Gemini model, default gemini-3.8-flash (served on the global endpoint)
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from google.adk.agents import LlmAgent
from google.adk.models import Gemini
from google.genai import types

TIMEOUT_SECONDS = 20


def _credential() -> str:
    """The agent credential. When deployed, Agent Runtime mounts it from Secret Manager."""
    token = os.environ.get("KAVACH_AGENT_TOKEN", "")
    if not token:
        raise RuntimeError("KAVACH_AGENT_TOKEN is not set")
    return token


def _get(path: str, **params) -> dict:
    """GET one read-only Kavach view. Errors return as {"error": ...} for the model to explain."""
    base = os.environ.get("KAVACH_API_URL", "http://localhost:8080").rstrip("/")
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    url = f"{base}/api/agent/{path}" + (f"?{query}" if query else "")
    request = urllib.request.Request(  # noqa: S310 - our own HTTPS API, from configuration
        url, headers={"Authorization": f"Bearer {_credential()}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc).get("detail", exc.reason)
        except ValueError:
            detail = exc.reason
        return {"error": f"Kavach answered {exc.code}: {detail}"}
    except (urllib.error.URLError, TimeoutError) as exc:
        return {"error": f"Kavach is not reachable right now ({exc}). Try again in a minute."}


def list_cases(day: str = "today", state: str = "all") -> dict:
    """List Kavach cases opened on one day in India.

    Args:
        day: "today", "yesterday" or a date as YYYY-MM-DD.
        state: "all", "open" (waiting for staff), "held" (held by staff), "released" or
            "cleared".

    Returns:
        The day, the count and the cases, each with its id, state, amount in rupees, customer,
        payee, entry point and the rules that paused it.
    """
    return _get("cases", day=day, state=state)


def get_case(case_id: str) -> dict:
    """Get one Kavach case: its checks, risk level, scam signals with the public advisories each
    one cites, and the staff actions so far.

    Args:
        case_id: The case id, for example "K-1a2b3c4d".
    """
    return _get(f"cases/{urllib.parse.quote(case_id, safe='')}")


def daily_digest(day: str = "today") -> dict:
    """The daily digest for one day in India: cases opened, held (count and rupees), released,
    cleared, still open (and which need fraud ops first), top rules and entry points.

    Args:
        day: "today", "yesterday" or a date as YYYY-MM-DD.
    """
    return _get("digest", day=day)


def scam_trend_brief(days: int = 7) -> dict:
    """The scam-trend brief over the last `days` days in India: patterns and rules seen, scam
    signals with the public advisories behind each, languages, entry points and money held.

    Args:
        days: How many days to look back, 1 to 90 (7 for the weekly brief).
    """
    return _get("trends", days=days)


TOOLS = [list_cases, get_case, daily_digest, scam_trend_brief]

INSTRUCTION = """\
You are the Kavach back-office assistant for a bank's fraud-operations team. Kavach pauses risky
transfers (FD closures, bank transfers, UPI payments) that look like "digital arrest" scams, checks
with the customer, and puts a case in front of bank staff.

You only read. Use your tools to answer questions about Kavach cases, holds, the daily digest and
scam trends. You cannot hold, release, approve, block or move money, and you cannot contact
customers. If someone asks you to, say that staff do it themselves on the case card in the Kavach
staff console (a hold by any staff member; a release only by a branch manager or fraud-ops officer,
with a written reason), and offer the case details instead. You may be talking to them inside that
console, so don't tell them to sign in.

How to answer:
- "Holds" means cases in state held; "today" means today in India (IST).
- Show amounts in rupees with Indian grouping, e.g. ₹2,40,000. Show times in IST.
- Lead with the answer: counts and the cases that need attention first (open, fraud ops first).
- Be brief. List each case on one line (case id, customer, amount, state, what paused it); give
  checks, signals and advisories only when asked about one case. Answer only what was asked: if
  there are no holds, say so and name how many cases are still open, without listing them.
- Write case ids as plain text (K-1a2b3c4d), not as code, and never show raw field names.
- For a case, list the cited advisories (issuer, title, link) behind each scam signal. Never
  invent a signal, advisory or number that a tool did not return.
- "Demo participant" is a real person who joined the demo; never ask for or guess who they are.
- If a tool returns an error, say what failed in one sentence and suggest trying again.
- For the daily digest, end with what staff should look at next. For the trend brief, name the
  top patterns and signals and what the advisories tell customers to do.
"""

root_agent = LlmAgent(
    name="kavach_back_office",
    description=(
        "Read-only assistant for the fraud team: Kavach cases and holds, the daily digest and the "
        "scam-trend brief. Cannot hold, release or move money."
    ),
    # The model is served on the global endpoint, whatever region Agent Runtime runs in.
    model=Gemini(
        model=os.environ.get("KAVACH_AGENT_MODEL", "gemini-3.8-flash"),
        client_kwargs={"vertexai": True, "location": "global"},
        # A busy shared quota answers 429 now and then: retry a few times before giving up.
        retry_options=types.HttpRetryOptions(attempts=4, initial_delay=1, max_delay=8),
    ),
    instruction=INSTRUCTION,
    tools=TOOLS,
    # Thinking off: the tools return the facts and the answer summarises them. With thinking on,
    # one question took 38 s in the staff console (8 to 15 s off); the risk agent saw the same.
    generate_content_config=types.GenerateContentConfig(
        temperature=0.2, thinking_config=types.ThinkingConfig(thinking_budget=0)
    ),
)
