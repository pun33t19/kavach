"""Ask Kavach: the staff console's chat with the back-office agent (ticket 12).

A signed-in staff member types a question in the console. The app passes it to the back-office
agent on Agent Runtime and returns the answer. The agent only reads: it has four read tools and a
credential that works only on the GET-only /api/agent routes. So the chat cannot hold, release or
move money, whatever is typed into it (invariant 1).

Each staff member gets their own agent sessions: the user id sent to Agent Runtime is always the
signed-in staff member's id, so nobody can continue someone else's conversation.

Agent Runtime's REST API, as used by the Agent Platform SDK:
  POST https://<region>-aiplatform.googleapis.com/v1/<runtime>:query
       {"class_method": "async_create_session", "input": {"user_id": ...}}
  POST https://<region>-aiplatform.googleapis.com/v1/<runtime>:streamQuery?alt=sse
       {"class_method": "async_stream_query", "input": {"message", "user_id", "session_id"}}
The stream is one JSON event per line (ADK events: model text, tool calls, tool results).
"""

import asyncio
import json

import httpx

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
_credentials = None


class AssistantError(Exception):
    """Agent Runtime answered, but not with something we can show."""


def _access_token() -> str:
    """An OAuth token for the app's own service account (or the developer's, locally)."""
    global _credentials
    import google.auth
    import google.auth.transport.requests

    if _credentials is None:
        _credentials, _ = google.auth.default(scopes=SCOPES)
    if not _credentials.valid:
        _credentials.refresh(google.auth.transport.requests.Request())
    return _credentials.token


def _endpoint(runtime: str) -> str:
    """projects/<p>/locations/<region>/reasoningEngines/<id> -> its regional REST URL."""
    parts = runtime.split("/")
    if len(parts) != 6 or parts[0] != "projects" or parts[4] != "reasoningEngines":
        raise AssistantError("not an Agent Runtime resource name")
    return f"https://{parts[3]}-aiplatform.googleapis.com/v1/{runtime}"


def parse_events(body: str) -> dict:
    """The final answer and the tools the agent used, from a streamQuery response body."""
    reply, tools = "", []
    for raw in body.splitlines():
        line = raw.strip().removeprefix("data:").strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("error") or event.get("error_code"):
            raise AssistantError("the agent reported an error")
        texts = []
        for part in (event.get("content") or {}).get("parts") or []:
            if part.get("function_call"):
                tools.append(part["function_call"].get("name", ""))
            elif part.get("text") and not part.get("thought"):
                texts.append(part["text"])
        if texts:
            reply = "".join(texts)  # the last text event is the answer
    if not reply:
        raise AssistantError("the agent gave no answer")
    return {"reply": reply.strip(), "tools": tools}


async def ask(
    runtime: str, *, user_id: str, message: str, session_id: str | None, timeout: float
) -> dict:
    """Ask the back-office agent one question in a session (a new one if none is given)."""
    url = _endpoint(runtime)
    token = await asyncio.to_thread(_access_token)
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=timeout, headers=headers) as client:

        async def new_session() -> str:
            response = await client.post(
                f"{url}:query",
                json={"class_method": "async_create_session", "input": {"user_id": user_id}},
            )
            response.raise_for_status()
            return str(response.json()["output"]["id"])

        async def query(session: str) -> httpx.Response:
            return await client.post(
                f"{url}:streamQuery",
                params={"alt": "sse"},
                json={
                    "class_method": "async_stream_query",
                    "input": {"message": message, "user_id": user_id, "session_id": session},
                },
            )

        session = session_id or await new_session()
        response = await query(session)
        if response.status_code >= 400 and session_id:
            # The session is gone (the agent was redeployed) or is not this user's: start afresh.
            session = await new_session()
            response = await query(session)
        response.raise_for_status()
    return {"session_id": session, **parse_events(response.text)}
