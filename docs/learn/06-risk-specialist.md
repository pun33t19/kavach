# 06 · Risk Specialist over A2A with advisory citations

Ticket: #5 · Phase 2

## What we built

The **Risk Specialist**: a separate Gemini agent that reads the voice-check transcript and the
transfer context and returns a **risk assessment**. It runs as its own private Cloud Run service
(`kavach-risk`), and the app calls it over **A2A**.

```
app (kavach-app)                              kavach-risk (private)
risk_client.assess() ──A2A, identity token──► to_a2a(RiskSpecialist)
                                               ├─ analyst: LlmAgent, gemini-3.8-flash, JSON schema
                                               ├─ citation guard (code)  ── fail ─► retry once
                                               └─ level rule (code)       ── fail again ─► escalate
   ◄── RiskAssessment JSON ────────────────────┘
re-check: schema + guard + level again (the app trusts nothing on the wire)
```

An assessment carries: `status` (`ok` or `escalated`), `level`, `score`, `signals` (type, the
customer's exact words, cited advisory ids), the cited `advisories` (issuer, title, date, URL), a
private `staff_prompt` and an `emotion_cue`. `can_clear` is true only for `status=ok` and
`level=low`.

## The design (your decisions)

| Decision | In code |
|---|---|
| **All three guard checks** | `assessment.guard()`: (1) every cited id exists in the corpus; (2) the advisory's `covers` includes the signal's type; (3) the evidence quote appears in what the *customer* said, never in Kavach's own questions |
| **Reject the whole assessment and escalate** | Any guard error rejects everything. One retry with the reasons fed back; a second failure returns `status=escalated`, `level=null`: staff decide, money stays paused. Flags are never dropped one by one, because dropping a flag lowers risk |
| **Code decides the level** | `decide_level()`: high if score ≥ 0.7 or any critical signal; medium if score ≥ 0.4 or any warning signal; otherwise low. The model never sends a level |

Critical signals: `authority_impersonation`, `arrest_threat`, `isolation_secrecy`,
`remote_access`, `money_for_verification`. Warning signals: `fake_documents`,
`illegal_activity_accusation`, `urgency_pressure`, `credential_request`. (The plan had an "info"
type for transaction context; it was dropped because the transfer context is an input the staff
already see, not a flag that needs a citation.)

## Concepts

### A2A and the agent card

A2A (Agent2Agent) is an open protocol for one agent to call another over HTTP (JSON-RPC). ADK's
`to_a2a(agent)` turns our agent into an A2A server and publishes an **agent card** at
`/.well-known/agent-card.json`: name, description, skills, and the URL to call. The card must
advertise the address callers actually use, so `KAVACH_RISK_AGENT_URL` is `http://localhost:8081`
locally, `http://risk:8081` in Docker, and `https://kavach-risk-<number>.asia-south1.run.app` on
Cloud Run (computed in `deploy.sh` before the service exists).

The app side uses the `a2a-sdk` client: `create_client(url)` reads the card, then
`send_message()` posts the request. The final reply is the agent's last message, published by
ADK's executor as the task's artifact.

### Private service, identity token

`kavach-risk` rejects requests without a Google identity token for an account with
`roles/run.invoker` (we granted it only to the `kavach-app` service account in ticket #15). On
Cloud Run, `risk_client` fetches a token for the risk URL from the metadata server
(`google.oauth2.id_token.fetch_id_token`) and sends it as `Authorization: Bearer …`. Locally and in
Docker the URL is plain `http://`, so no token is needed.

### Structured output

The analyst is an `LlmAgent` with `output_schema=ModelAssessment`, which asks Gemini for JSON in
that shape. We still parse and validate it ourselves (`parse_model_output`), because a schema
request is not a guarantee.

### Grounding on an advisory corpus

`risk/advisories.json` holds 14 public advisories (RBI, I4C, MHA, DoT, TRAI, ED, CBIC, CBI). Each
has an id, issuer, date, URL, a summary in our own words and the signal types it **explicitly**
covers. Every entry was read at its URL on 2 Dec 2026. Where the official page blocked automated
reading (PIB, NITI Aayog), we used a news or broadcaster report quoting the official advisory and
marked it `"source": "report"`; we did not cite anything we could not read. The whole corpus goes
into the analyst's instructions.

### The custom agent

`RiskSpecialist` is an ADK `BaseAgent` subclass. Each attempt builds a fresh analyst whose
instructions include the previous attempt's rejection reasons. The analyst's own events are not
passed on, so each attempt sees only the request, and the A2A reply is a single final message.
Model errors count as failed attempts, so an outage escalates instead of crashing.

## Defense in depth on the app side

`risk_client.recheck()` re-runs the schema check, the guard and the level rule on the reply. A
tampered or buggy reply ("ok, low" with an invented quote) becomes `escalated`; a wrong level is
recomputed. Any network or protocol failure also returns `escalated`. An outage can never clear
a check.

## Try it

```bash
uv run kavach-risk                       # terminal 1: the A2A service on :8081
uv run kavach                            # terminal 2: the app
curl -s localhost:8081/.well-known/agent-card.json | head
```

Signed in as staff, `POST /api/staff/risk/assess` with
`{"transfer_id": "...", "transcript": [{"speaker": "customer", "text": "..."}]}` returns the
assessment. The voice agent (ticket 06) uses the same `risk_client.assess()`.

## Evaluation

Run on 2 Dec 2026: `uv run kavach-eval-risk` (30 synthetic transcripts: 5 languages × 3 scam + 3
genuine, 5 runs each, `gemini-3.8-flash` on Vertex AI, concurrency 6). The full report is written to
`eval/out/` (git-ignored); this is the summary.

| Language | pass^5 | Per-run accuracy |
|---|---|---|
| Hinglish | 100% (6/6) | 100% |
| Hindi | 100% (6/6) | 100% |
| Tamil | 100% (6/6) | 100% |
| Telugu | 100% (6/6) | 100% |
| Marathi | 100% (6/6) | 100% |

- No retries and no escalations in 150 runs: every answer passed the citation guard first time.
- Scores were far apart: every scam scored at least 0.98, every genuine case at most 0.05.
- Latency: median 10.8 s, p90 72 s, max 178 s. The tail comes from 6 parallel requests queueing at
  Vertex AI; a single call took 4 to 10 s in the smoke test. Ticket 06 must call the Risk
  Specialist in the background and never make the customer wait in silence.

**Re-run with thinking off (ticket #6):** Gemini's default "thinking" step made some calls take over a
minute, so the Risk Specialist now runs with `thinking_budget=0` (`KAVACH_RISK_THINKING_BUDGET`). The
same 30 × 5 eval stayed at pass^5 100% in all five languages, with median latency down from 10.8 s
to 5.1 s (p90 still ~72 s under 6 parallel requests: Vertex's tail). The app also hedges slow calls
(learning note 07).

**Read this result honestly.** These transcripts are clear-cut on purpose: scams name the agency,
the threat and the transfer, genuine cases give an ordinary reason. Real calls are noisier,
shorter and more ambiguous (a customer who says little, or is coached to say "it's for my
son's business"). Ticket #10 is the real test: voice under call noise, harder and ambiguous cases,
and pass^5 again in all five languages.

What pass^5 means: a transcript passes only if all 5 runs are right. A scam is "right" when it
reaches staff (medium, high or escalated); a genuine case is "right" only when it is verified low,
so the voice agent could clear it.

## Tests (`tests/test_risk.py`, 31 tests, fake model)

| Area | What is proven |
|---|---|
| Corpus | Ids, HTTPS URLs, ISO dates, valid covers; every signal type is citable |
| Level rule | Boundaries at 0.4 and 0.7; warning → medium; critical → high even at a low score |
| Guard | Accepts real citations; rejects an invented id, a real advisory that does not cover the signal, invented evidence, a quote of Kavach's own question, and a signal with no citation; normalisation across scripts |
| Agent | Verified assessment with code-decided level; genuine → low and `can_clear`; invented citation retried with the reason in the new instructions; two failures escalate; malformed JSON escalates; model errors escalate; invalid request escalates without calling the model |
| A2A | Real `to_a2a` app in-process: agent card URL and `/health`; full client round trip |
| App client | Unreachable service escalates; a tampered reply escalates; a wrong level is recomputed |
| Staff route | Needs sign-in; passes the transfer context and the customer's language |

## Known gaps

- Transcripts are synthetic and need native-speaker review (Hindi, Tamil, Telugu, Marathi).
- About 5–10 s per assessment: the voice agent (ticket 06) should call it in the background
  while the conversation continues.
- The transcript is untrusted text inside the prompt (prompt injection); the instructions say to
  treat it as data, and Model Armor screening arrives in ticket 11.

## Concepts to remember

- **The model proposes, code decides**: quotes, citations and the level are checked or computed
  in code.
- **Fail safe**: every error path ends at "staff decide", never at "release".
- **A2A**: agents talk over HTTP; the agent card says who they are and where to call.
- **Grounding**: a small, versioned, verified corpus beats "the model knows".
