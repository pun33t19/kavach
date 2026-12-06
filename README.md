<p align="center">
  <img src="docs/images/banner.png" alt="Kavach: a bank-side voice agent that stops digital-arrest scams before the money leaves. The model proposes, code decides, a person owns the money." width="100%">
</p>

<p align="center">
  <a href="https://github.com/pun33t19/kavach/actions/workflows/ci.yml"><img src="https://github.com/pun33t19/kavach/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://kavach-app-286953050063.asia-south1.run.app"><img src="https://img.shields.io/badge/live_demo-Cloud_Run-4285F4?logo=googlecloud&logoColor=white" alt="Live demo on Cloud Run"></a>
  <a href="https://youtu.be/G81CzwWp6wo"><img src="https://img.shields.io/badge/demo_video-YouTube-FF0000?logo=youtube&logoColor=white" alt="Demo video on YouTube"></a>
  <a href="https://kavach-docs-286953050063.asia-south1.run.app"><img src="https://img.shields.io/badge/docs-full_guide-0B5D4B" alt="Documentation"></a>
  <img src="https://img.shields.io/badge/tests-384-2FB383" alt="384 tests">
  <img src="https://img.shields.io/badge/scam_calls_cleared-0_of_75-0B5D4B" alt="0 of 75 scam calls cleared in the noisy voice eval">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Gemini_Live-gemini--3.8--live-8E75B2?logo=googlegemini&logoColor=white" alt="Gemini Live">
  <img src="https://img.shields.io/badge/Gemini_Flash-gemini--3.8--flash-8E75B2?logo=googlegemini&logoColor=white" alt="Gemini Flash">
  <img src="https://img.shields.io/badge/Agent_Development_Kit-2.15-4285F4?logo=google&logoColor=white" alt="Agent Development Kit 2.15">
  <img src="https://img.shields.io/badge/A2A-protocol-4285F4" alt="A2A">
  <img src="https://img.shields.io/badge/Agent_Runtime-Vertex_AI-4285F4?logo=googlecloud&logoColor=white" alt="Agent Runtime">
  <img src="https://img.shields.io/badge/Model_Armor-4285F4?logo=googlecloud&logoColor=white" alt="Model Armor">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
</p>

<p align="center">
  <b><a href="https://kavach-app-286953050063.asia-south1.run.app">Live demo</a></b> ·
  <b><a href="https://youtu.be/G81CzwWp6wo">Demo video</a></b> ·
  <b><a href="https://kavach-docs-286953050063.asia-south1.run.app">Documentation</a></b> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#architecture-on-google-cloud">Architecture</a> ·
  <a href="#evaluation">Evaluation</a> ·
  <a href="docs/learn/">Build log</a>
</p>

<p align="center"><sub>Built solo by <b>Puneet Shetty</b> (team GodofCode) · Build with Google Gemini · PS03: Customer &amp; Frontline Voice Agents</sub></p>

---

**Kavach stops "digital arrest" scams at the one place the scammer can't reach: inside the bank,
before the money leaves.**

In a digital arrest, scammers posing as CBI, police or customs officers keep a frightened person,
often a senior citizen, on a video call for hours, forbid them to tell anyone, and make them move
their own savings. The customer authorises every transfer, so the bank's fraud systems see nothing
wrong. India lost **₹1,935.51 crore across 1,23,672 cases in 2024**. Until now, the only defence
has been a branch employee's instinct.

When the bank's own rules flag a risky transfer, Kavach pauses it and **the bank calls the customer
inside its own app**. A Gemini Live agent talks to them in Hindi, Hinglish, Marathi, Tamil or
Telugu. A second agent, the Risk Specialist, checks every claim against 14 public advisories and the
customer's own words. **Code decides the risk level, and a person at the bank decides about the
money.**

> The model proposes. Code decides. A person owns the money.

<p align="center">
  <img src="docs/images/customer-flow.png" alt="Five phone screens: the transfer is paused, the bank calls inside its app, the customer talks or taps, code decides, and honest customers go on." width="100%">
</p>

<table>
  <tr>
    <td width="50%" align="center"><img src="docs/images/call-answer.gif" alt="A real, locked Android phone answering the bank's in-app call and hearing the consent line." width="260"><br><sub><b>A real phone.</b> The bank's call wakes a locked Android phone; the customer answers and hears the consent line.</sub></td>
    <td width="50%" align="center"><img src="docs/images/call-interrupt.gif" alt="The customer talks over Kavach mid-sentence and it stops at once to listen." width="260"><br><sub><b>Barge-in.</b> The customer cuts Kavach off mid-sentence; it stops at once and answers.</sub></td>
  </tr>
</table>

<p align="center">▶ <b><a href="https://youtu.be/G81CzwWp6wo">Watch the 2-minute demo</a></b> · or read the <a href="https://kavach-docs-286953050063.asia-south1.run.app">full documentation</a></p>

## Contents

- [Highlights](#highlights)
- [The problem](#the-problem)
- [How it works](#how-it-works)
- [A tour of the app](#a-tour-of-the-app)
- [Architecture on Google Cloud](#architecture-on-google-cloud)
- [Safety invariants](#safety-invariants)
- [Evaluation](#evaluation)
- [Research behind it](#research-behind-it)
- [Try the live demo](#try-the-live-demo)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Deploy](#deploy)
- [Project layout](#project-layout)
- [Design principles](#design-principles)
- [Status and limits](#status-and-limits)
- [Builder](#builder)

## Highlights

- **The bank calls inside its own app.** Never on the phone line, which anyone can spoof. The call
  names the exact transfer and amount, wakes a locked phone through Web Push, and a customer who
  can't talk freely answers by tapping.
- **Five languages, by voice.** Gemini Live with ADK `run_live`: consent first, then up to three
  calm questions. It never says "scam" to someone a scammer may be listening to.
- **Two agents over A2A.** The voice agent talks; a private Risk Specialist on Gemini Flash judges.
  Every signal must cite one of 14 public RBI, I4C, MHA, DoT, TRAI, ED, CBIC or CBI advisories and
  quote the customer's own words, or code rejects it.
- **Code sets the level, not the model.** Fixed, tested thresholds turn verified signals into
  low, medium or high. A call that showed concern once can never clear.
- **The AI never touches money.** The voice agent has four tools and none of them moves money.
  Holds need a staff member and a single-use confirmation token; releases need a manager or
  fraud-ops officer and a written reason.
- **Three entry points, one check.** App transfers, UPI payments (declined first, verified after)
  and a counter check on the teller's tablet all run the same agent, rules and sign-off.
- **Measured under noise.** 150 calls through the real voice path in five languages, with TV,
  street and branch noise over a simulated phone line: **0 of 75 scam calls cleared**.
- **A back office that only reads.** Ask Kavach on Agent Runtime answers the fraud team with four
  read-only tools; Cloud Scheduler triggers a 9:00 morning digest written from code-counted numbers.
- **About four cents a check.** $0.0424 in model usage per voice check, measured.

## The problem

<p align="center">
  <img src="docs/images/problem.gif" alt="Animated: ₹1,935 crore lost in 2024 across 1,23,672 cases; a fake CBI officer calls, a digital arrest on video, the victim moves their own savings, and no bank rule stops it." width="100%">
</p>

The scam follows the same steps every time: a fake officer calls about a seized parcel or a
laundering case, moves to video for a "digital arrest", isolates the victim, and has them break
FDs or send money "for verification". Every recorded rescue so far came from a person at a branch
noticing: SBI Hyderabad held a ₹13 lakh withdrawal for three days; a Bank of Baroda clerk in
Ahmedabad saved ₹27 lakh, the fifth major rescue there in a month. Kavach makes that instinct run
every time, on every channel.

Number rules like the 1600 series help when a scammer pretends to be the bank. A digital-arrest
scammer pretends to be the police, usually on WhatsApp video, so the moment the scam touches the
bank is when the victim moves money. More in [the problem](https://kavach-docs-286953050063.asia-south1.run.app/problem.html)
and [research](https://kavach-docs-286953050063.asia-south1.run.app/research.html) pages.

## How it works

```mermaid
sequenceDiagram
  autonumber
  participant C as Customer app
  participant A as kavach-app
  participant L as Gemini Live
  participant R as Risk Specialist (A2A)
  participant S as Staff console
  C->>A: Close FD of ₹4,00,000
  A->>A: Rules fire: transfer paused, check created
  A-->>C: In-app call rings (Web Push, full screen)
  C->>L: Answers. Consent line, then calm questions
  loop After each customer answer
    A->>A: Model Armor screens the turn
    A->>R: Transcript so far
    R-->>A: Signals + advisory citations + quotes
    A->>A: Citation guard, then code sets the level
  end
  L->>A: clear_check()
  A->>A: cleared, clear_pending_ack or escalated
  A-->>S: Case with evidence, if not cleared
  S->>A: Teller confirms hold (staff token)
```

1. **The bank's rules flag the transfer.** Plain code, not AI: a premature FD closure of
   ₹2,00,000 or more, ₹50,000 or more to a payee added in the last 24 hours, a senior moving three
   times their usual largest transfer, UPI patterns, repeat attempts, or a payee already in another
   customer's case. App and branch transfers wait in cooling-off; a risky UPI payment is declined
   first.
2. **The bank calls inside its own app.** A full-screen call with a verified badge, the transfer
   and the amount. "Can't talk right now?" switches to a tap check.
3. **Kavach talks to the customer.** Consent first. If they decline, staff verify by hand and the
   money stays paused.
4. **The Risk Specialist scores every answer**, in the background. A citation guard checks that
   each cited advisory exists, covers that behaviour, and that the quote is the customer's own
   words. Failures are retried once, then escalated.
5. **An outcome, decided by code.** `cleared` (up to ₹5,00,000), `clear_pending_ack` (above it,
   waits for one staff acknowledgement), `escalated` or `declined_consent`. Anything uncertain goes
   to a person: a timeout, a bad citation, a Model Armor block, the risk service being down.

The full flow, every rule threshold and every outcome are in
[How Kavach works](https://kavach-docs-286953050063.asia-south1.run.app/how-it-works.html).

## A tour of the app

<table>
  <tr>
    <td width="50%"><img src="docs/images/staff-case.png" alt="A staff console case: the transfer, the rules that fired, the risk level, each signal with its advisory and the customer's quote, and a suggested question."><br><b>The case card.</b> Each signal with the advisory it cites and the customer's own words, plus a private prompt for the teller.</td>
    <td width="50%"><img src="docs/images/staff-case-held.png" alt="A held case: release needs a manager or fraud-ops officer and a written reason; alert the trusted contact; prepare the 1930 packet."><br><b>Held, by a person.</b> Release needs a manager or fraud-ops officer and a reason. Alert the trusted contact; prepare the 1930 packet.</td>
  </tr>
  <tr>
    <td><img src="docs/images/insights.png" alt="Insights: money protected, scams stopped, outcomes over time, a day-by-hour heatmap and a tile map of India."><br><b>Insights.</b> Money protected, scams stopped and hotspots by week, month or year, over two years of labelled synthetic history.</td>
    <td><img src="docs/images/packet-1930.png" alt="The pre-filled 1930 complaint packet."><br><b>The 1930 packet.</b> Every field a person needs to report on 1930 or cybercrime.gov.in. Kavach prepares it and never files it.</td>
  </tr>
  <tr>
    <td><img src="docs/images/demo-panel.png" alt="The demo panel: start a bank call, a counter check, UPI history, the SMS inbox, join the demo as yourself, reset."><br><b>Demo panel.</b> Start a bank call or a counter check, build UPI history, read the simulated SMS inbox, or join the demo as yourself.</td>
    <td><img src="docs/images/landing.png" alt="The landing page with links to the customer app, staff console, Insights and the demo panel."><br><b>Landing page.</b> One place to reach the customer app, the staff console, Insights and the demo panel.</td>
  </tr>
</table>

## Architecture on Google Cloud

<p align="center">
  <img src="docs/images/architecture.gif" alt="Animated architecture: the customer app, UPI app, branch tablet and staff console talk to kavach-app on Cloud Run; it calls Gemini Live, Model Armor, the private kavach-risk service over A2A with Gemini Flash, and the back-office agent on Agent Runtime." width="100%">
</p>

```mermaid
flowchart TB
  PWA["Customer app (PWA)<br/>pause screen, in-app call, tap check"]
  Tablet["Branch tablet<br/>counter check"]
  Staff["Staff console<br/>cases, holds, Ask Kavach, Insights"]
  Sched["Cloud Scheduler<br/>9:00 morning digest"]
  App["kavach-app on Cloud Run, asia-south1<br/>mock core banking + rules · voice gateway (ADK run_live)<br/>staff and agent APIs · SQLite"]
  Live["Gemini Live<br/>gemini-3.8-live"]
  Armor["Model Armor<br/>screens every turn"]
  Risk["kavach-risk on Cloud Run (private)<br/>ADK Risk Specialist + citation guard"]
  BO["Agent Runtime, us-central1<br/>back-office agent, 4 read-only tools"]
  Flash["Gemini Flash<br/>gemini-3.8-flash"]
  Ops["Secret Manager · Cloud Trace"]
  PWA -- "WebSocket audio" --> App
  Tablet -- "WebSocket audio" --> App
  Staff -- "HTTPS, signed session" --> App
  Sched -- "OIDC identity token" --> App
  App -- "Live API" --> Live
  App -- "screen" --> Armor
  App -- "A2A + identity token" --> Risk
  App -- "streamQuery (reads back via GET /api/agent)" --> BO
  Risk --> Flash
  BO --> Flash
  App -.-> Ops
```

| Component | What it does |
|---|---|
| **kavach-app** (Cloud Run, asia-south1) | One FastAPI service: mock core banking and its rules, the customer PWA, the staff console, the demo panel, and the voice gateway that streams audio between the phone and an ADK agent on Gemini Live. The browser never holds a Google credential. |
| **kavach-risk** (Cloud Run, private) | The Risk Specialist: an ADK agent served over A2A on Gemini Flash, with the citation guard. Only the app's service account may invoke it. |
| **Back-office agent** (Agent Runtime) | Answers Ask Kavach and writes the morning digest's summary. Four read-only views and nothing else ([ADR 0005](docs/adr/0005-back-office-agent-credential.md)). |
| **Model Armor** | Screens every customer turn for prompt injection before the Risk Specialist sees it. If it's down, the check can't clear. |
| **Cloud Scheduler** | Calls the app at 9:00 India time; accepted only with a Google-signed identity token from its own service account. |
| **Secret Manager, Cloud Trace** | Secrets out of the image and repo; one trace per call across both services, with no customer words on any span. |

Each service has its own least-privilege service account. Details:
[architecture](https://kavach-docs-286953050063.asia-south1.run.app/architecture.html),
[the voice agent](https://kavach-docs-286953050063.asia-south1.run.app/voice-agent.html),
[the Risk Specialist](https://kavach-docs-286953050063.asia-south1.run.app/risk-specialist.html).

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

Gemini never sets the risk level, never chooses an outcome without the verified assessment, and
can never clear a check on its own say-so. The worst a bad model answer can do is send a case to a
staff member. See [Safety and trust](https://kavach-docs-286953050063.asia-south1.run.app/safety.html).

## Evaluation

<p align="center">
  <img src="docs/images/evaluation.gif" alt="Animated evaluation: 150 noisy calls in five languages; no scam call cleared; honest customers mostly cleared, the rest went to staff." width="100%">
</p>

**Risk Specialist, text** ([report](eval/results/risk_text_2026-12-02.md)): 30 transcripts (3 scam
and 3 genuine in each of 5 languages), 5 runs each. **pass^5 100%**: every transcript got the right
level in all five runs.

**The whole voice path under call noise**: 150 calls through the real `/api/voice` gateway, 30
scenarios × 5 runs, with Cloud TTS customers in 5 languages, TV, street or branch-babble noise at 10
or 5 dB SNR, and a simulated phone line (300–3400 Hz, 8 kHz, mu-law). The first run found four
failure causes; each got a fix and a test, then I ran it again.

| Measure | First run ([5 Dec](eval/results/voice_2026-12-05.md)) | After the fixes ([6 Dec](eval/results/voice_2026-12-06.md)) |
|---|---|---|
| Scam calls that cleared | 1 of 75 | **0 of 75** (74 escalated, 1 declined consent) |
| Genuine calls cleared | 35 of 75 | **46 of 75** (12 after one staff acknowledgement) |
| Genuine calls sent to staff (false alarms) | 36 of 75 | 27 of 75 |
| pass^5 (all five runs right) | 11 of 30 | **17 of 30** |
| Per-run accuracy | 71% | 80% |
| Reply latency, p50 / p95 | 1.6 s / 11.8 s | **1.4 s / 7.8 s** |
| Cost per check | $0.077 | **$0.0424** |

| Fix | What the first run showed |
|---|---|
| Echo filter | The recogniser heard Kavach's own question as the customer's answer |
| Decision nudge | Kavach talked on and never called `record_consent` or `clear_check` |
| Risk ratchet | The one cleared scam went medium, medium, then low |
| Barge-in tuned for noise | A TV or a busy branch kept interrupting Kavach |

Barge-in came back for the demo with low start sensitivity, 300 ms prefix padding and the app's echo
gate. A Hinglish re-run kept pass^5 at 3/6 with 0 of 15 scams cleared. The system fails safe by
design: every error lands on the side of a person looking at the transfer. False alarms are the open
problem. Full details: [Evaluation](https://kavach-docs-286953050063.asia-south1.run.app/evaluation.html).

## Research behind it

Before writing code I researched seven questions for PS03, each finding with a source:
customer-service pain in India, frontline workers, voice-AI evidence, fraud data, regulation,
competitors, and five candidate ideas ranked against the judging rubric.

- **Branch staff are the last barrier.** Every reported rescue follows the same steps: notice
  distress, ask, delay, bring in family or police, call 1930.
- **AI assist helps novices most** (+34% issues resolved per hour; Brynjolfsson et al., QJE 2025),
  and **companies are liable for what their bots say** (Moffatt v. Air Canada, 2024). So every flag
  is grounded and checked.
- **Code-switched speech raises ASR error rates by 30–50%** relative, so I tested in five languages
  under noise instead of assuming it works.
- **The DPDP Rules 2025** treat voice as personal data needing a plain, purpose-specific notice. So:
  spoken consent first, and no recordings.
- **Monzo, Revolut and Starling** already confirm calls inside their apps, and India's 1600 series
  is the same idea on the phone network.

The condensed research, sources and gaps are on the
[research page](https://kavach-docs-286953050063.asia-south1.run.app/research.html).

## Try the live demo

The app runs at **https://kavach-app-286953050063.asia-south1.run.app**. Every customer, account and
case in it is synthetic, and a redeploy resets it.

1. Open the demo panel at [`/demo/`](https://kavach-app-286953050063.asia-south1.run.app/demo/) and
   start a bank call to a demo customer.
2. Answer the call in the customer app at
   [`/customer/`](https://kavach-app-286953050063.asia-south1.run.app/customer/). Register with the
   code from the demo panel's SMS inbox.
3. Sign in to the staff console at
   [`/staff/`](https://kavach-app-286953050063.asia-south1.run.app/staff/) to see the case, the
   signals and the customer's own words.

| Role | Username | Password | Can do |
|---|---|---|---|
| Teller | `teller` | `CPA5kJCcEdC30a7O` | Review cases, confirm a hold, alert a family member, Ask Kavach, Insights |
| Branch manager | `manager` | `CPA5kJCcEdC30a7O` | Everything a teller can, plus release a hold with a written reason |
| Fraud-ops officer | `fraudops` | `CPA5kJCcEdC30a7O` | The same as a branch manager |

## Quick start

Needs Docker and a Google Cloud project with Vertex AI enabled.

```bash
git clone https://github.com/pun33t19/kavach.git && cd kavach
gcloud auth application-default login   # once: credentials are mounted, never copied
cp .env.example .env                     # set KAVACH_GCP_PROJECT, KAVACH_SIGNING_KEY,
                                         # KAVACH_DEMO_STAFF_PASSWORD
docker compose up --build                # http://localhost:8080
```

| Path | What is there |
|---|---|
| `/customer/` | The customer app. Register with the code from the demo panel's SMS inbox, then close an FD. |
| `/staff/` | The staff console. Sign in as `teller`, `manager` or `fraudops` with the demo staff password. |
| `/staff/insights/` | The morning digest and charts over two years of synthetic history. |
| `/demo/` | The demo panel: start a bank call, a counter check, UPI history or a reset. |

The demo script is in [docs/demo-script.md](docs/demo-script.md).

### Without Docker

```bash
uv sync
uv run kavach-risk    # Risk Specialist (A2A) on :8081
uv run kavach         # app on :8080
```

`KAVACH_TRACING=console` prints OpenTelemetry spans to the terminal.

### Tests and evals

```bash
uv run pytest                                           # 384 tests, no network
uv run ruff check . && uv run ruff format --check .
uv run kavach-eval-risk                                 # text eval (calls Gemini)
uv run kavach-eval-voice --languages hinglish --runs 5  # noisy voice eval, one language
```

## Configuration

All settings are `KAVACH_*` environment variables; [`.env.example`](.env.example) explains each.

| Variable | What it does |
|---|---|
| `KAVACH_GCP_PROJECT`, `KAVACH_GCP_LOCATION` | Vertex AI project, and the endpoint for Gemini Flash (`global`) |
| `KAVACH_LIVE_MODEL`, `KAVACH_FLASH_MODEL` | `gemini-3.8-live` and `gemini-3.8-flash` |
| `KAVACH_SIGNING_KEY` | Signs staff sessions and confirmation tokens |
| `KAVACH_DEMO_STAFF_PASSWORD` | Shared password for the seeded staff; empty turns staff sign-in off |
| `KAVACH_CONFIRMATION_TOKEN_SECONDS` | How long a hold or release token is valid (default 120) |
| `KAVACH_VAPID_PRIVATE_KEY` | Web Push for the bank call; empty means the in-app banner only |
| `KAVACH_ARMOR_TEMPLATE` | Model Armor template; empty turns screening off locally |
| `KAVACH_META_*`, `KAVACH_TWILIO_*`, `KAVACH_EMAIL_*` | Live WhatsApp, SMS and email for opted-in demo participants only |

## Deploy

```bash
scripts/gcp-setup.sh                  # once: APIs, service accounts, secrets, roles, Model Armor
MIN_INSTANCES=1 scripts/deploy.sh     # both services to Cloud Run (resets demo data)
scripts/deploy-agent.sh               # the back-office agent to Agent Runtime
scripts/schedule-digest.sh            # once: the 9:00 morning digest (Cloud Scheduler)
scripts/deploy-docs.sh                # the documentation site (nginx on Cloud Run)
```

## Project layout

| Path | What is there |
|---|---|
| `src/kavach/bank/` | Mock core banking: transfers, risk rules, cases, holds, staff and agent APIs, alerts, the 1930 packet, Insights |
| `src/kavach/voice/` | The voice agent (ADK, Gemini Live), the check controller and the WebSocket gateway |
| `src/kavach/risk/` | The Risk Specialist agent, the advisory corpus and the citation guard |
| `agents/kavach_back_office/` | The read-only back-office agent, deployed to Agent Runtime |
| `src/kavach/web/static/` | Customer PWA, staff console, demo panel, landing page (plain HTML, CSS, JS) |
| `eval/` | Eval scenarios and committed results |
| `docs/learn/` | 18 learning notes, one per ticket: what was built, why, how it works, how to verify it |
| `docs/adr/` | Architecture decisions |
| `docs/site/` | The documentation site, built from this repository's Markdown |
| `docs/testing/manual-test-plan.md` | Step-by-step checks on a real phone |

## Design principles

1. **The model proposes, code decides, a person owns the money.** Gemini understands and suggests;
   plain code checks every claim and sets the level; only staff hold or release.
2. **Every flag cites a public advisory** and quotes the customer. No citation, no flag.
3. **Fail towards a person.** Timeouts, outages, bad citations and injections all escalate. Nothing
   uncertain clears.
4. **Don't tip off the scammer.** Kavach never says "scam", never says the money is frozen, and
   never says what raised a concern.
5. **Consent first, no recordings.** Spoken consent before analysis; signals and short quotes only.
6. **Measure on the real path.** Evals run through the real gateway and models, under noise, and the
   reports are committed with their failures.

## Status and limits

A hackathon prototype on synthetic data.

- Core banking is a mock (SQLite) with invented customers.
- The bank call is in-app only. A 1600-series number through a Twilio or Exotel streaming bridge is
  the next step, and the agent would not change.
- The eval voices and phone line are synthetic; the models and code path are real.
- False alarms on honest calls in heavy noise are still too frequent.
- The Insights charts run on two years of invented history, labelled "synthetic history" on the
  page.

More in [Limits and next steps](https://kavach-docs-286953050063.asia-south1.run.app/roadmap.html).

## Builder

Designed and built solo by **Puneet Shetty** ([@pun33t19](https://github.com/pun33t19)), team
GodofCode, for the Build with Google Gemini hackathon (PS03: Customer & Frontline Voice Agents),
26 November to 6 December 2026. Every ticket has a learning note in [`docs/learn/`](docs/learn/),
and the whole story is on the [documentation site](https://kavach-docs-286953050063.asia-south1.run.app).
