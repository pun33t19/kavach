# Kavach

A bank-side voice agent that stops "digital arrest" scams before the money leaves.

Built for the Build with Google Gemini hackathon (PS03: Customer and Frontline Voice Agents), team
GodofCode.

## The problem

"Digital arrest" scammers pose as CBI, police or customs officers. They keep a frightened customer,
often a senior citizen, on a video call for hours, forbid them to tell anyone, and make them move
their own savings: break an FD, send NEFT/RTGS to a new payee, or pay by UPI. The customer
authorises every transfer, so the bank's rules see nothing wrong. India lost ₹1,935.51 crore across
1,23,672 such cases in 2024 (MHA reply in Parliament). Today the only defence is a teller's
instinct, and only at the branch.

## What Kavach does

1. **The bank's own rules flag the transfer.** Ordinary code in core banking, not AI. For example,
   a premature FD closure of ₹2,00,000 or more, a new payee, or a senior moving 3x their usual amount.
   App and branch transfers wait in a cooling-off state; a risky UPI payment is declined first.
2. **The bank calls inside its own app.** It does not use the phone line, which anyone can spoof.
   The call names the exact transfer and amount. A customer who cannot talk freely answers by
   tapping.
3. **Kavach talks to the customer**, in Hindi, Hinglish, Marathi, Tamil or Telugu (Gemini Live).
   It asks for consent first and asks a few calm questions. It never says "scam" to someone who may
   have a scammer listening.
4. **A Risk Specialist agent scores the conversation**, over A2A (Gemini Flash). Every signal must
   cite a public RBI, I4C or police advisory, or code rejects it. Code, not the model, decides the
   risk level.
5. **People decide about money.** A genuine customer's check clears in about a minute. Anything
   else goes to the staff console. There a teller confirms a hold, and only a manager or fraud-ops
   officer can release it, with a written reason. Staff can alert the trusted contact and prepare
   the 1930 complaint packet for a person to submit.

The same check runs at the branch, on the teller's tablet. In the staff console, a read-only
back-office agent answers the fraud team's questions ("show today's Kavach holds"), and an Insights
page charts scams stopped by week, month and year. Every morning at 9:00, Cloud Scheduler asks for
a digest of the day before: code counts the numbers, and the agent writes a short summary of them.

## Architecture

```mermaid
flowchart LR
  subgraph Phone["Customer's phone"]
    PWA["Customer app (PWA)<br/>pause screen, in-app call, tap check"]
  end
  subgraph Branch["Branch and back office"]
    Staff["Staff console<br/>case queue, holds, counter check,<br/>Ask Kavach, Insights"]
  end
  subgraph Run["Cloud Run, asia-south1"]
    App["kavach-app (FastAPI)<br/>mock core banking + risk rules<br/>voice gateway: ADK Live agent<br/>staff and agent APIs, SQLite"]
    Risk["kavach-risk (private)<br/>ADK Risk Specialist over A2A<br/>citation guard"]
  end
  subgraph Google["Google Cloud"]
    Live["Gemini Live<br/>gemini-3.8-live"]
    Flash["Gemini Flash<br/>gemini-3.8-flash"]
    Armor["Model Armor<br/>prompt-injection screen"]
    BO["Agent Runtime, us-central1<br/>back-office agent (read-only)"]
    Sched["Cloud Scheduler<br/>9:00 morning digest"]
    Ops["Secret Manager, Cloud Trace"]
  end
  PWA <-- "WebSocket audio" --> App
  Staff <-- "HTTPS, signed session" --> App
  App <-- "Live API" --> Live
  App -- "screen each turn" --> Armor
  App -- "A2A, identity token" --> Risk
  Risk --> Flash
  Staff -- "Ask Kavach" --> App
  App -- "streamQuery" --> BO
  Sched -- "OIDC identity token" --> App
  BO -- "GET /api/agent, read-only credential" --> App
  BO --> Flash
  App -.-> Ops
  Risk -.-> Ops
```

- **kavach-app** is one FastAPI service. It holds the mock core banking system and its risk
  rules, the customer app, the staff console and demo panel, and the voice gateway. The gateway
  streams audio between the phone and an ADK agent on Gemini Live. The browser never holds Google
  credentials.
- **kavach-risk** is the Risk Specialist, an ADK agent served over A2A. It is private: only the
  app's service account may call it.
- **The back-office agent** runs on Agent Runtime. It answers Ask Kavach in the staff console and
  writes the morning digest's summary. It can call four read-only views and nothing else (see
  [ADR 0005](docs/adr/0005-back-office-agent-credential.md)).
- **Cloud Scheduler** calls the app at 9:00 India time for the morning digest. The app accepts the
  call only with a Google-signed identity token from the scheduler's own service account.
- Each service has its own service account with least privilege. Secrets live in Secret Manager.
  Traces go to Cloud Trace, with no prompts or customer words in them.

## Safety invariants

These are rules in code, each proven by tests (`uv run pytest`), not prompt instructions.

| # | Invariant | Where it is enforced | Proven by |
|---|---|---|---|
| 1 | **The AI never moves, holds, releases or blocks money.** | The voice agent has exactly four tools, none touching money. The hold executor refuses to run without a staff-minted, single-use confirmation token. The back-office agent's credential works only on GET routes. | `test_tools_are_exactly_the_four_and_none_moves_money`, `test_hold_without_a_token_is_refused`, `test_agent_routes_are_read_only` |
| 2 | **Releasing a hold needs a manager or fraud-ops officer and a written reason.** Every staff action is audited with the person's identity. | `kavach.bank.holds` | `test_teller_cannot_release`, `test_release_needs_a_written_reason` |
| 3 | **Kavach never submits a 1930 complaint itself.** It prepares a packet; a person submits it. | `kavach.bank.protect` | `test_kavach_never_submits_a_complaint_itself` |
| 4 | **No raw audio is stored.** Cases keep risk signals and short evidence snippets. | voice gateway | `test_no_audio_is_ever_saved` |
| 5 | **Consent first.** Nothing is analysed before the customer agrees. If they decline, staff verify by hand and the money stays paused. | `kavach.voice.check` | `test_nothing_is_analysed_before_consent`, `test_declining_consent_escalates_and_keeps_money_paused` |
| 6 | **Synthetic data only**, except people who opt in to join the demo as themselves. Their numbers and emails are masked everywhere and never logged, and their records are deleted after 24 hours. | `kavach.bank.devices`, `kavach.alerts` | `test_participants_are_masked_and_no_contact_details_leave`, `test_participants_are_deleted_after_24_hours`, `test_the_scheduler_deletes_participants_on_a_quiet_day` |
| 7 | **Every risk flag cites an advisory.** Unknown or mismatched citations are rejected, retried once, then escalated. | citation guard, `kavach.risk.assessment` | `test_guard_rejects_an_invented_advisory`, `test_guard_rejects_a_signal_without_citations` |

The model proposes; code decides. Gemini never sets the risk level, never chooses an outcome
without the verified assessment, and can never clear a check on its own say-so. Anything
uncertain goes to a person: a timeout, a bad citation, a Model Armor block, the risk service being
down, or a declined consent.

## Evaluation

**Risk Specialist, text** ([report](eval/results/risk_text_2026-12-02.md)): 30 transcripts (3 scam
and 3 genuine in each of 5 languages), 5 runs each. pass^5 was **100%**: every transcript got the
right level in all five runs.

**Full voice path under call noise** ([report](eval/results/voice_2026-12-06.md)): 150 calls
through the real `/api/voice` gateway. That is 30 scenarios x 5 runs, with Cloud TTS customers in 5
languages, TV, street or branch-babble noise at 10 or 5 dB SNR, and a simulated phone line
(300–3400 Hz, 8 kHz, mu-law).

| Measure | Result |
|---|---|
| Scam calls that cleared | **0 of 75**: 74 escalated to staff, 1 declined consent (money stays paused) |
| Genuine calls cleared | 46 of 75 (12 of them after one staff acknowledgement, for large amounts) |
| Genuine calls sent to staff (false alarms) | 27 of 75. They cost a staff review, not the customer's money |
| pass^5 (all five runs right) | 17 of 30 scenarios |
| Reply latency | p50 1.4 s, p95 7.8 s |
| Cost per check | about $0.04 (Live session plus Risk Specialist) |

The system fails safe by design: every error lands on the side of a human looking at the transfer.
False alarms are the open problem; [learning note 09](docs/learn/09-noisy-voice-eval.md) breaks down
where they come from.

## Quick start

Needs Docker and a Google Cloud project with Vertex AI enabled.

```bash
gcloud auth application-default login   # once: credentials are mounted, never copied
cp .env.example .env                     # set KAVACH_GCP_PROJECT, KAVACH_SIGNING_KEY,
                                         # KAVACH_DEMO_STAFF_PASSWORD
docker compose up --build
```

Then open http://localhost:8080:

- `/customer/`: the customer app. Register a customer with the code from the demo panel's SMS
  inbox, then close an FD.
- `/staff/`: the staff console. Sign in as `teller`, `manager` or `fraudops` with the demo staff
  password.
- `/staff/insights/`: the morning digest and charts over two years of synthetic history.
- `/demo/`: the demo panel, for starting a bank call, a counter check, UPI history or a reset.

The demo script is in [docs/demo-script.md](docs/demo-script.md).

### Without Docker

```bash
uv sync
uv run kavach-risk    # Risk Specialist on :8081
uv run kavach         # app on :8080
```

`KAVACH_TRACING=console` prints OpenTelemetry spans to the terminal.

### Tests and checks

```bash
uv run pytest                                          # 380 tests, no network
uv run ruff check . && uv run ruff format --check .
uv run kavach-eval-risk                                # text eval (calls Gemini)
```

### Deploy

```bash
scripts/gcp-setup.sh                  # once: APIs, service accounts, secrets, roles
MIN_INSTANCES=1 scripts/deploy.sh     # both services to Cloud Run (resets demo data)
scripts/deploy-agent.sh               # the back-office agent to Agent Runtime
scripts/schedule-digest.sh            # once: the 9:00 morning digest job (Cloud Scheduler)
```

## Repository map

| Path | What is there |
|---|---|
| `src/kavach/bank/` | Mock core banking: transfers, risk rules, cases, holds, staff and agent APIs, alerts, the 1930 packet |
| `src/kavach/voice/` | The voice agent (ADK, Gemini Live), the check controller and the WebSocket gateway |
| `src/kavach/risk/` | The Risk Specialist agent, the advisory corpus and the citation guard |
| `agents/kavach_back_office/` | The read-only back-office agent, deployed to Agent Runtime |
| `src/kavach/web/static/` | Customer PWA, staff console, demo panel, landing page (plain HTML, CSS, JS) |
| `eval/` | Eval transcripts and committed results |
| `docs/learn/` | One learning note per ticket: what was built, why, how it works, how to verify it |
| `docs/adr/` | Architecture decisions |
| `docs/testing/manual-test-plan.md` | Step-by-step checks on a real phone |

## Built with

Gemini Live (`gemini-3.8-live`) and Gemini Flash (`gemini-3.8-flash`) on Vertex AI · Agent
Development Kit 2.15 · A2A · Agent Runtime · Model Armor · Cloud Run · Cloud Scheduler · Secret
Manager · Cloud Trace · Cloud Text-to-Speech (eval voices).

## Status and limits

A hackathon prototype on synthetic data.

- Core banking is a mock (SQLite).
- The bank call is in-app only. A 1600-series phone number through a streaming bridge is the next
  step, and the agent would not change.
- The Insights charts run on two years of invented history, labelled "synthetic history" on the
  page.
- False alarms on genuine calls under heavy noise are still too frequent.
