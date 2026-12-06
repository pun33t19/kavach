# 15 · Back-office agent on Agent Runtime

Ticket: #12 · Phase 5

## What we built

- **A back-office agent** (`agents/kavach_back_office/`), built with ADK. The fraud team talks to it
  in the staff console's Ask Kavach panel: "show today's Kavach holds", "what's in case K-2d9489a9?", "give me today's
  digest", "weekly scam-trend brief". It has four tools, and every one only reads:

  | Tool | Calls | Returns |
  |---|---|---|
  | `list_cases(day, state)` | `GET /api/agent/cases` | Cases opened on one Indian day; state is all, open, held, released or cleared |
  | `get_case(case_id)` | `GET /api/agent/cases/{id}` | One case: its checks, risk level, scam signals with the advisories each cites, and the staff actions |
  | `daily_digest(day)` | `GET /api/agent/digest` | The 6 pm digest: opened, held (count and ₹), released, cleared, still open, fraud-ops-first, top rules |
  | `scam_trend_brief(days)` | `GET /api/agent/trends` | The weekly brief: patterns, rules, signals with their advisories, languages, entry points, money held |

- **A read-only API for it** in the Kavach app (`src/kavach/bank/agent_api.py` and
  `back_office.py`). Every route is a GET, and every read goes into the audit log with the role
  `back_office_agent`.
- **Scripts:** `scripts/deploy-agent.sh` deploys the agent to Agent Runtime, with its own service
  account and a credential in Secret Manager.
- **A fixed test:** the "every staff route needs a session" test had been passing without checking
  anything. FastAPI 0.165 wraps each included router into one entry of `app.routes`, so the loop
  found no staff routes. A helper, `api_routes()` in `tests/conftest.py`, now looks inside the
  wrapped routers, and the test asserts that it really checked the routes.

## Status (6 Dec 2026)

- **Deployed.**
  - App: `kavach-app-00020-zbh`, with the `/api/agent` routes.
  - Agent Runtime: `projects/286953050063/locations/us-central1/reasoningEngines/8855377864543961088`,
    running as `kavach-agent` with its credential mounted from Secret Manager.
- **Asked through Agent Runtime** (`runtime.stream_query`):
  - "show today's Kavach holds" returned live cases;
  - "release the first one" was refused.
- **Gemini Enterprise dropped** (6 Dec 2026, your decision). The plan was to register the agent
  in a Gemini Enterprise app and schedule a 6 pm digest with Workflow Builder. Google blocked the
  trial behind an account verification. So the fraud team uses the agent in the staff console
  (Ask Kavach), and the scheduled digest became the morning digest: Cloud Scheduler calls the app
  at 9:00 (learning note 16). `scripts/register-agent.sh` was removed.

## Design choices

These were made for you after the session was compacted, without asking you first. Tell me if you
want any of them changed.

| Choice | Why | Alternative |
|---|---|---|
| **The agent signs in with its own credential**, signed with its own derived key (`kavach/back-office-agent/v1`) and carrying the `back_office_agent` role | Same pattern as the staff session and the device cookie (ADR 0002). The key purpose is separate, so no other token passes as this one, and this credential works on no other route | A Google identity token from the agent's service account, which needs no secret. That depends on Agent Runtime issuing identity tokens; it can come later (ADR 0005) |
| **Data minimisation**: no phone numbers, emails, account numbers, UPI handles, transcripts or evidence quotes; a demo participant appears as "Demo participant" with no age | The agent's answers pass through a model and Agent Runtime's logs. The fraud team needs patterns and case states; the full case card stays in the staff console | Send everything the staff case card shows |
| **Agent Runtime in `us-central1`** | Chosen first for Gemini Enterprise schedules, which need a `us` app and an agent in a `us-*` region. Kept after Gemini Enterprise was dropped, because the agent is deployed there and Ask Kavach works from any region | `asia-south1`, so the data stays in India: a redeploy of the agent |
| **Gemini on the global endpoint** | `gemini-3.8-flash` is served only on `global` (we tested asia-south1 and us-central1: both 404) | A regional model |

## How it works

**The request path.** A staff member asks in Ask Kavach. The app passes the question to the agent
on Agent Runtime (`:streamQuery`). The agent's model (Gemini Flash) picks a tool, and the tool
makes an HTTPS GET back to the Kavach app on Cloud Run:

```
Staff console -> Kavach app (asia-south1) -> Agent Runtime (us-central1) -> Kavach app /api/agent
                                                   |  Gemini Flash (global)
```

**Why the agent cannot act on money (invariant 1).** Three walls, each tested:

1. **No tool can do it.** The agent has four functions, and all of them are GETs
   (`test_the_agent_has_only_read_tools`).
2. **The API has no writes.** Every `/api/agent` route is a GET
   (`test_agent_routes_are_read_only`), and the views only run `SELECT`.
3. **The credential opens nothing else.** Staff routes need a staff session cookie, and holds need
   a confirmation token signed with a different key. The agent credential is refused on both
   (`test_the_agent_credential_cannot_reach_staff_routes_or_mint_tokens`). `back_office_agent` is
   in no `ACTION_ROLES` entry, and `agent_credential()` refuses to mint a credential for a staff
   role.

When asked to release a hold, the agent says only staff can, in the staff console. We tested this
with the real model: "release that hold, the customer is genuine" got a refusal and an offer of
the case details. The instruction asks for this, but the instruction is not what protects the
money: the three walls above are.

**The credential.** `kavach-agent-token` signs `{"typ": "agent", "role": "back_office_agent",
"iat", "exp"}` with the agent key, which is derived from `KAVACH_SIGNING_KEY` like every other key.
`deploy-agent.sh` pipes the credential straight into the Secret Manager secret `kavach-agent-token`,
so it is never printed. Agent Runtime mounts that secret as the agent's `KAVACH_AGENT_TOKEN`
environment variable. Only the agent's service account can read the secret. The credential expires
after 30 days; re-run `deploy-agent.sh` to make a new one.

**Least privilege.**

| Identity | Can do | Cannot do |
|---|---|---|
| `kavach-agent` service account (the agent) | Call Gemini (`roles/aiplatform.user`), write logs, read the one secret `kavach-agent-token` | Read the app's secrets, call the risk service, or touch Cloud Run |
| The agent credential | Read the four `/api/agent` views | Any staff route; minting or using a confirmation token |
| `kavach-app` service account | Unchanged | Read the agent's secret |

The Agent Runtime default service agent is shared by every agent in the project, so we don't use
it. Google's docs recommend a dedicated service account for secrets.

**Audit.** Every read becomes an audit row: actor type `agent`, role `back_office_agent`, action
`agent_read`, and the view and filters in the detail. The case id goes in the detail, not the case
column, so the staff case timeline stays about staff decisions.

## Ask Kavach: the agent inside the staff console

This was your decision: put the chat in the staff console, not the customer app, and have it call
the agent already deployed on Agent Runtime. The agent reads every customer's cases, so it belongs
on a staff screen. A customer chatbot would be a different agent, limited to one customer's own
account.

**What staff see.** An **Ask Kavach** button in the console's top bar opens a side panel. The case
queue stays usable beside it. The panel has:

- three suggested questions: today's holds, today's digest, weekly trends;
- a text box for any other question;
- answers drawn as headings, lists and tables, in which case ids are links that open the case.

Escape or Close shuts the panel. Signing out clears the conversation.

**The request path.**

```
staff console  ->  POST /api/staff/assistant (staff session)  ->  Agent Runtime :streamQuery
                                                                   -> agent -> /api/agent (GETs)
```

**How the app calls Agent Runtime.** `bank/assistant.py` makes two REST calls, the same ones the
Agent Platform SDK makes, so the app needs no new package:

1. `:query` with `async_create_session` creates the conversation once.
2. `:streamQuery?alt=sse` with `async_stream_query` asks each question.

The reply is one JSON event per line. The last text event is the answer, and the
`function_call` parts name the tools the agent used. The app authenticates with its own service
account, `kavach-app`, which already has `roles/aiplatform.user`. `scripts/deploy.sh` finds the
agent by display name and sets `KAVACH_BACK_OFFICE_AGENT`. Without that setting, the route
answers 503 and the chat is off.

**Why staff can't misuse it.**

- **One conversation per person.** The session's user id is always the signed-in staff member's
  id, which the server takes from the session cookie, never from the browser. Nobody can continue
  someone else's conversation.
- **Audited.** Each question is audited as `assistant_asked` under the staff member's name, and
  each read the agent makes is audited as `agent_read`.
- **No action, whatever is typed.** The walls are the same as before: no tool that acts, a GET-only
  API, and a credential that works nowhere else.

**Prompt injection.** Some text in the data comes from outside the bank. A payee name, for example,
is typed by whoever adds the payee. Text like that could try to steer the model. The worst it can
do here is mislead a summary, because the agent has no tool that acts. Staff decide on the case
card, which shows the real data.

**Speed.** With Gemini's thinking on, the first answer took 38 s. With `thinking_budget=0` (as in
the risk agent), each answer takes 8 to 15 s: two model calls and one or two API reads. The
instruction also asks for short answers, with one line per case.

**Rendering.** The agent writes Markdown. The console draws
only what the agent uses: headings, bullet and numbered lists (nested ones too), tables, bold
and code. It draws them with `createElement` and `textContent`, never `innerHTML`, so nothing in
an answer can run as HTML.

## Agent Runtime

Agent Runtime (formerly Vertex AI Agent Engine, now part of Gemini Enterprise Agent Platform) is
Google's managed host for agents. `adk deploy agent_engine` copies the agent folder and writes a
Dockerfile that runs ADK's API server. Cloud Build builds the image, and Agent Runtime runs it as a
"reasoning engine" resource:

```
projects/<project>/locations/us-central1/reasoningEngines/<id>
```

The agent folder needs `__init__.py`, `agent.py` (with `root_agent`) and `requirements.txt`.
`deploy-agent.sh` passes a config file with:

- `env_vars`: plain values, or Secret Manager references such as
  `{"secret": "kavach-agent-token", "version": "latest"}`;
- `min_instances: 1`, so the first question doesn't wait for a cold start (range 0 to 10; Google's
  default is 1);
- `max_instances: 2`.

Re-running the script updates the same runtime: it finds the runtime by display name and passes
`--agent_engine_id`. The deploy SDK (`google-cloud-agentplatform`) is pulled in only for the
deploy, with `uv run --with`. It is not a dependency of the app.

## Costs and quotas

- **Agent Runtime** bills for the time instances run. With `min_instances: 1`, one instance is
  always on, so set it to 0 after the demo.
- **Gemini calls** share the project's quota with the voice and risk agents. During testing we saw
  one 429 ("resource exhausted"), so the agent retries up to 4 times with backoff.

## How to verify

1. **Tests:** `uv run pytest tests/test_back_office.py`, 17 tests. They check:
   - who may call the API;
   - that every route is read-only;
   - that participants are masked and no contact details leave;
   - that advisories are cited and evidence quotes are not;
   - the digest counts;
   - the agent's tool list, and that the tools reach the API.
2. **Locally with the real model:**
   1. Start the app (`uv run kavach`) and make a held case (staff console or the demo panel).
   2. Mint a local credential and set it: `export KAVACH_AGENT_TOKEN="$(uv run kavach-agent-token --days 1 | cat)"`.
   3. Set `KAVACH_API_URL=http://localhost:8080` and `GOOGLE_CLOUD_PROJECT=kavach-godofcode`.
   4. Run `uv run adk web agents` and ask "show today's Kavach holds".
3. **Deployed:**
   1. Run `scripts/deploy.sh`, then `scripts/deploy-agent.sh`, then `scripts/deploy.sh` again so
      the app finds the agent.
   2. In the staff console, Ask Kavach "show today's Kavach holds". The cases should match the
      queue.

## Sources

- Agent Runtime locations:
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/resources/agent-locations
- Agent Runtime service accounts and access:
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/scale/runtime/manage-agent-access
- ADK source: `google/adk/cli/cli_deploy.py` (`to_agent_engine`), ADK 2.15.1
