# 15 · Back-office agent in Gemini Enterprise

Ticket: #12 · Phase 5

## What we built

- **A back-office agent** (`agents/kavach_back_office/`), built with ADK. The fraud team talks to it
  in Gemini Enterprise: "show today's Kavach holds", "what's in case K-2d9489a9?", "give me today's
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
  account and a credential in Secret Manager. `scripts/register-agent.sh` adds it to a Gemini
  Enterprise app.
- **A fixed test:** the "every staff route needs a session" test had been passing without checking
  anything. FastAPI 0.165 wraps each included router into one entry of `app.routes`, so the loop
  found no staff routes. A helper, `api_routes()` in `tests/conftest.py`, now looks inside the
  wrapped routers, and the test asserts that it really checked the routes.

## Status (6 Dec 2026)

- **Deployed.**
  - App: `kavach-app-00020-zbh`, with the `/api/agent` routes.
  - Agent Runtime: `projects/286953050063/locations/us-central1/reasoningEngines/8855377864543961088`,
    running as `kavach-agent` with its credential mounted from Secret Manager.
- **Asked through Agent Runtime** (`runtime.stream_query`, not through Gemini Enterprise):
  - "show today's Kavach holds" returned live cases;
  - "release the first one" was refused.
- **Gemini Enterprise is blocked by Google.** Starting the 30-day trial worked: the APIs are on
  and the console said "successfully onboarded". Creating the app (`Kavach fraud team`, location
  `us`) then failed: "To activate Gemini Enterprise trial, additional account verification is
  required. Please contact your Google Cloud sales representative or submit an Enterprise
  enquiry" (tracking number c6947204817362211).
- **Not done yet**, until Google verifies the account (or there is a licensed app):
  - registering the agent in Gemini Enterprise;
  - the Workflow Builder schedules.

  `scripts/register-agent.sh` and the steps below are ready for that.
- **Demo without Gemini Enterprise:** the Agent Runtime playground in the console (Agent
  Platform > Agent Runtime > Kavach back office > Playground), or `adk web agents` locally.

## Design choices

These were made for you after the session was compacted, without asking you first. Tell me if you
want any of them changed.

| Choice | Why | Alternative |
|---|---|---|
| **The agent signs in with its own credential**, signed with its own derived key (`kavach/back-office-agent/v1`) and carrying the `back_office_agent` role | Same pattern as the staff session and the device cookie (ADR 0002). The key purpose is separate, so no other token passes as this one, and this credential works on no other route | A Google identity token from the agent's service account, which needs no secret. That depends on Agent Runtime issuing identity tokens; it can come later (ADR 0005) |
| **Data minimisation**: no phone numbers, emails, account numbers, UPI handles, transcripts or evidence quotes; a demo participant appears as "Demo participant" with no age | Gemini Enterprise is a different product, used by more people. The fraud team needs patterns and case states; the full case card stays in the staff console | Send everything the staff case card shows |
| **Agent Runtime in `us-central1`** | Workflow Builder schedules need a multi-region Gemini Enterprise app (us or eu), and a `us` app accepts only agents in `us-*` regions | `asia-south1` with a `global` app: data stays in India, but the 6 pm schedule may not run |
| **Gemini on the global endpoint** | `gemini-3.8-flash` is served only on `global` (we tested asia-south1 and us-central1: both 404) | A regional model |

## How it works

**The request path.** A person asks in Gemini Enterprise. Gemini Enterprise passes the question to
the agent on Agent Runtime. The agent's model (Gemini Flash) picks a tool, and the tool makes an
HTTPS GET to the Kavach app on Cloud Run:

```
Gemini Enterprise (us)  ->  Agent Runtime (us-central1)  ->  Kavach app /api/agent (asia-south1)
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

**Rendering.** The agent writes Markdown, which Gemini Enterprise shows too. The console draws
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

## Registering in Gemini Enterprise

1. **A person makes the app.** This is a one-time step in the console: Gemini Enterprise > Create
   app. It needs a Gemini Enterprise subscription or a 30-day trial, which means accepting Google's
   terms, so it is the bank's (or your) step, not the script's. Choose the location **us** (see
   above). Note the app id.
2. **Register the agent.** Do one of these:
   - In the console: the app > Agents > Add agent > "Custom agent via Agent Runtime", then paste
     the resource name that `deploy-agent.sh` printed.
   - From the terminal: `GE_APP_ID=<id> GE_LOCATION=us scripts/register-agent.sh`, which calls the
     Discovery Engine API at `POST …/v1alpha/…/assistants/default_assistant/agents` with an
     `adkAgentDefinition.provisionedReasoningEngine.reasoningEngine`.

   Gemini Enterprise reads the **description** to decide when to use the agent, so it names the
   questions the agent answers.

Region rules: an app in `global` takes an agent in any region, an app in `us` only `us-*`, and an
app in `eu` only `europe-*`.

## Workflow Builder: the 6 pm digest and the weekly brief

In the Gemini Enterprise app, under Agents > Workflow Builder:

1. **New workflow: "Kavach 6 pm digest".** Add a **Schedule** trigger: daily, 18:00, time zone
   Asia/Kolkata.
2. **Add an agent step:** choose Kavach back office, with the prompt "Give today's Kavach daily
   digest."
3. **Run it once in preview** to get a sample digest, then activate it.
4. **Second workflow: "Kavach weekly scam-trend brief".** Schedule it for Monday at 09:00
   Asia/Kolkata, with the prompt "Give the weekly scam-trend brief for the last 7 days."

Things to know:

- **Location.** Schedules run only in a multi-region app (us or eu).
- **Credentials.** A schedule runs with its author's credentials, which expire every 14 days.
  Refresh them (the agent > Schedule > Refresh schedules), or the schedule stops.
- **Timing.** A run can start up to about 5 minutes late.
- **Output.** It goes to the chat history. Any step that affects other people (such as sending an
  email) pauses for a person to approve it.
- **Unchecked.** Google's pages don't say whether a workflow's agent step can pick a custom ADK
  agent, or only Agent Designer agents. Check in the console. If it can't, use the Schedule tab
  of a chat agent with the same prompt, or ask the agent the same question at 6 pm.

## Editions and quotas

- **Editions.**
  - Business is for teams of up to 300, from US$21 per seat per month, with a 30-day trial.
  - Standard and Plus (Plus from US$30 per seat per month) add enterprise controls, higher quota
    and unlimited seats, also with a 30-day trial.
  - Check current prices before quoting them.
- **Registering agents** uses the daily `agents.create` quota:
  - Standard: 1 per user per day, pooled;
  - Plus: 10 per user per day;
  - Frontline: 0.

  Re-running `register-agent.sh` updates the agent instead of creating a second one, so it uses
  none.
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
   1. Run `scripts/deploy.sh`, then `scripts/deploy-agent.sh`, then register the agent.
   2. In Gemini Enterprise, ask "show today's Kavach holds". The cases should match the staff
      console.

## Sources

- Register and manage ADK agents hosted on Agent Runtime:
  https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent
- Workflow Builder, schedules:
  https://docs.cloud.google.com/gemini/enterprise/docs/workflow-builder/schedule-chat-agent and
  https://docs.cloud.google.com/gemini/enterprise/docs/workflow-builder/workflows
- Agent Runtime locations:
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/resources/agent-locations
- Agent Runtime service accounts and access:
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/scale/runtime/manage-agent-access
- Create a Gemini Enterprise app: https://docs.cloud.google.com/gemini/enterprise/docs/create-app
- Gemini Enterprise editions and trials: https://cloud.google.com/gemini-enterprise/faq
- ADK source: `google/adk/cli/cli_deploy.py` (`to_agent_engine`), ADK 2.15.1
