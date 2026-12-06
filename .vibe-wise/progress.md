# Learning Progress

## Pending decision
- Email-only live channel (learner's decision, 5 Dec 2026): Twilio trial rejects free-text SMS
  (572006, predefined templates only) and cannot buy a number; Meta blocked (developer registration
  refused). Android-phone SMS gateway (httpSMS / SMS Gateway for Android) deferred to later.
  Learner's action: Gmail app password into .env; then AI runs gcp-setup + deploy and a test email.
  Phone tests of #6 and #9 pending. Next ticket awaits the learner's go-ahead.

## UI design pass (ticket #13, 6 Dec 2026)
- Learner asked for a revamp with Hallmark, inspired by their fintech reference (teal, mint, peach,
  geometric sans). AI proposed the plan; learner chose: full redesign (not restyle) and Satoshi.
- AI explained: design tokens (one file of named colours, sizes, radii), OKLCH colour, card vs well
  surfaces. Kept every id and handler so the JS and tests run unchanged.
- Verified in Playwright at 1280 and 375; Hallmark lint clean on rendered pages; 323 tests pass.
- Follow-up, same day: learner asked for motion everywhere and a voice-agent animation. AI built
  it (purpose per animation, seen-sets for polled lists, AnalyserNode levels for the orb/bars),
  explained in the learning note. Live headless test found two real bugs (socket-handler race,
  glued transcript words), both fixed. Landing gained three real product screenshots. 324 tests.
  Concepts to quiz later: why polled lists need seen-sets; why the mic level is read after the
  echo gate; why no `await` may sit between opening a socket and attaching its handlers.
- Second follow-up, same day: learner asked how to justify an in-app call to judges, then chose all
  four suggested UI changes plus a heads-up banner with Answer/Decline that grows into a full-screen
  call. AI built it (Web Audio chime, vibration after user activation, View Transitions morph,
  mute/louder, call timer) and wrote the deck slide in `docs/deck/slides.md`. A11y catch: toggle
  buttons keep their label and use aria-pressed. Concepts to quiz later: why vibration needs a
  prior tap; how a shared `view-transition-name` morphs two different elements.

## Tab bar and account statement (follow-up to #13, 6 Dec 2026)
- Learner asked for an account statement and a cleaner app split into sections, suggesting a
  hamburger "or what iOS uses". AI gave feedback (tab bar keeps sections visible for older
  customers) and asked; learner chose: bottom tab bar, 4 tabs (Home, Send, UPI, Statement), seeded
  past history, and option A for genuine cases (staff hint line, no new money path).
- AI explained: past entries in their own table so the UPI rules never count them; statement read
  by device cookie, not customer id; participant history purged with them (invariant 6).
- Concepts to quiz later: why display-only data must not share a table with data rules read; why
  the endpoint takes the customer from the cookie; why tab switches don't animate.

## Branch entry point (ticket #7, 5 Dec 2026)
- AI explained: one brain, several entry points; staff-side socket vs device cookie; teller's
  observation as evidence vs invariant 7. Learner asked for suggestions; AI proposed and learner
  confirmed: "Start Kavach check" on branch cases opens a tablet panel; staff-only socket runs the
  same controller/agent/Risk Specialist/Model Armor/rules; customer hears the normal script; only
  the teller sees transcript, risk meter, signals, private prompts; "on a phone call" toggle = code-
  made signal with a fixed advisory citation, priority, can't clear, not undoable; story 12 = private
  suggested line for the teller; manager "Branch holds" queue; reused sign-off tests; live voice
  test by the learner.

## Eval fixes (ticket #10 follow-up, 5 Dec 2026)
- From the noisy eval (115 calls analysed): scams 58/60, genuine 25/55; street noise fine, TV/babble
  (speech-like) break calls: recognizer echo of Kavach's own question, background voices as the
  customer, tool calls skipped (no decision -> 4 min limit), one scam cleared after medium, medium,
  low. AI proposed four fixes; learner chose all four: echo filter, risk ratchet (no clear after a
  medium/high in the call), no barge-in (Live activity handling), decision nudge.

## Model Armor, repeat attempts, tracing (ticket #11, 5 Dec 2026)
- AI explained: prompt injection over a call, Model Armor scores text and code decides, invariant 7
  conflict for an injection "signal", time cost of Memory Bank and tracing. Learner asked for
  suggestions; AI proposed and learner confirmed: screen each customer turn (PI/jailbreak +
  malicious URI filters only); match -> escalate at once + code-made safety flag on the case card
  (not a risk signal); Model Armor down -> check cannot clear; two deterministic repeat rules (same
  customer with an open/escalated/held case within 7 days; payee/UPI ID in another customer's
  escalated/held case within 30 days) -> priority case linked to the earlier one; one-line
  prior-check note for the voice agent instead of Memory Bank; order: repeat, Model Armor, tracing
  if time; Memory Bank deferred.
- Learner's refinement (5 Dec 2026): small payments to familiar payees or retries shouldn't be
  flagged. Learner chose: repeat_attempt fires only for a new payee (24 h) or Rs 10,000+, and a
  repeat-only decline leaves the UPI ID's standing unchanged.

## UPI decline-and-verify (ticket #8, 5 Dec 2026)
- AI explained: why UPI can't be paused (real-time approve/decline, ~30 s timeout), rules need
  history. Learner asked how a bank sees UPI IDs (AI: every UPI debit request reaches the payer's
  bank with the payee VPA; history is in the bank's own records) and how to demo/test (AI: customer
  app's "Pay by UPI" stands in for any UPI app; API tests; seed history; @okdemo fictional handle).
- Learner asked for suggestions; AI proposed and learner confirmed: history gathered by core banking
  into pure rules (declined attempts count); max-size >= Rs 90,000; FD->UPI >= Rs 20,000 within 72 h;
  UPI ID typed directly with per-customer records (paid/verified/blocked); clear marks ID verified,
  customer pays again; escalation blocks ID until manager/fraud-ops Release with reason; decline
  notice (SMS inbox, push, screen); seed history + quick-picks + "Seed UPI history" demo button.
- Learner's own addition (from a real case in their family): 4th rule, rapid repeat small payments
  to one new UPI ID. Learner chose: fires on the 3rd payment within 10 min to the same never-paid
  ID, total >= Rs 10,000, any age, configurable.

## Noisy voice eval (ticket #10, 5 Dec 2026)
- AI explained: SNR, phone-line band (300-3400 Hz, 8 kHz), synthetic noise, time budget (900 calls
  for a full grid vs 150). Learner asked for suggestions; AI proposed and learner confirmed
  ("Implement this step"): fixed customer answers from the 30 text-eval scenarios, played when
  Kavach's turn ends; 6 conditions (TV/street/babble x 10/5 dB) rotated so scenario i skips
  condition i (balanced per language), all through a phone-line simulation; Google Cloud TTS voices
  (cached); local app + risk, throwaway DB, 4 parallel calls; md + JSON report; TTFA/reply latency
  p50/p95; cost estimate; Cloud TTS API enabled on kavach-godofcode.

## Trusted-contact relation (5 Dec 2026)
- Learner's requirement: personal alert ("your friend Suresh"), relation asked on joining.
- AI explained (on request): relation direction (flipping "son" needs gender), gendered "your" in
  hi/mr/te, free text vs fixed list. Learner asked for suggestions; AI proposed: ask from the
  contact's side, fixed gendered list (Friend male/female), body + subject + packet line, name-only
  fallback. Learner confirmed "Implement this step". Implemented: relation_to_contact column,
  alerts.RELATIONS (6 languages, native review pending), 14 tests.

## Risk Specialist (ticket #5)
- Explained (AI): A2A, agent cards, structured output, grounding; risk of invented or irrelevant
  citations. Learner asked for suggestions on the citation guard; AI offered 3 checks + whole-reject.
- Learner's decisions (2 Dec 2026): all three checks (id exists, advisory covers the signal type,
  evidence appears in transcript); any failure rejects the whole assessment and escalates to staff;
  code (not the model) decides the level.
- Accepted AI additions: one retry with guard feedback; critical/warning/info signal types; level
  rule high >=0.7 or critical, medium >=0.4 or warning, else low; app re-validates; eval pass
  definition (scam must reach staff, genuine must be low); synthetic transcripts.
- Implemented (2 Dec 2026, commit c6e1a41); deployed (kavach-risk-00005, kavach-app-00005); live app ->
  risk A2A call verified with identity token. Text eval pass^5 100% in all 5 languages (easy synthetic
  transcripts; latency median 10.8 s, p90 72 s under parallel load). Deviation: 'info' signal type
  dropped (transfer context is input, not a flag).

## Live voice check (ticket #6)
- Explained (AI): Gemini Live two-way audio, run_live, LiveRequestQueue, gateway, VAD/barge-in,
  tools; scammer may be listening; Risk Specialist latency ~10 s.
- Learner asked for suggestions and accepted both (2 Dec 2026):
  1. High-risk closing: standard safety line framed as advice to every customer (no "scam/fraud"),
     truthful money line (transfer stays paused until an officer checks; never claim a hold),
     offer (not order) to end the other call, offer officer callback, calm close with official
     number, then escalate. Never reveal what triggered concern.
  2. Rolling background assessments (single-flight, latest transcript), immediate safe close on any
     verified high, ~15 s deadline at the end then escalate; clear_check tool guarded by code
     (verified low + staff ack above Rs 5,00,000); escalate always allowed.
- Learner asked when the process starts; AI explained: at the money movement (risk rules pause),
  not on the scammer's call or app open.
- Learner asked what happens if the scammer is on a call at the same time. AI explained mic contention
  (same phone: voice check impossible during that call; other device: scammer may overhear) and that
  the pause already protects the money. Learner added all three AI proposals: pause-screen "Yes" opens
  a priority case (code-assigned citations, no LLM); "Can't talk? Answer by tapping" check (full-
  sentence answers sent once to the Risk Specialist; auto-fallback when mic busy/denied); busy-line
  marking for #9 retries. Learner asked when transcripts reach the Risk Specialist in each path;
  AI explained per path.
- Implemented (2 Dec 2026, commit 80e2ea9); deployed (kavach-app-00006). Real-speech e2e (macOS voices,
  real Live model) found and fixed: model asking for DOB, fragmented transcripts, redundant re-assessment,
  Flash thinking latency (turned off, hedged requests), call-ending bugs. Hinglish scam -> escalated;
  Tamil genuine -> clear_pending_ack. Real phone + microphone test by the learner pending.

## Protect pack (ticket #9)
- Explained (AI): the trusted-contact alert breaks the scammer's isolation; the contact must trust it
  (fake bank WhatsApps exist); sandbox 24 h session rule.
- Learner asked for suggestions and accepted (4 Dec 2026): name + relationship, rounded amount, plain
  calm statement that people posing as police/CBI may be pressuring the customer, ask to call/visit
  now, no links, "we never ask for money/OTP/links", official number + case reference, "if money was
  sent call 1930", in the contact's language; sent only by a staff click after a confirmed hold.
- Confirmed at Implementation checkpoint and implemented (4 Dec 2026). Added: real WhatsApp only for
  participants (synthetic numbers could belong to strangers).

## Real OTP delivery and self-registration (for ticket #9)
- Learner asked about sending real OTPs via Twilio. AI explained: synthetic customers have fake
  numbers; Indian domestic SMS needs DLT; Twilio's international route needs none; trial sends only to
  verified numbers; never brand as a real bank. Learner chose WhatsApp (Twilio sandbox), in ticket #9.
- Learner's idea: keep the five demo customers and let a person join the demo as themselves (name +
  number, code on WhatsApp, verify). AI flagged: invariant 6 conflict (real personal data, DPDP Act),
  sandbox join step, public-form abuse. Learner decided: amend invariant 6 (consent checkbox,
  masking, no logging, deletion on reset and after 24 h); form asks name, WhatsApp number, language,
  age, trusted contact name and number. Recorded on issue #9 and in CLAUDE.md.

## Customer PWA + push (ticket #16)
- Explained (AI): PWA, service worker, Web Push subscriptions, VAPID, iOS install requirement.
- Learner asked for options on device-to-customer linking; AI offered A (picker), B (pairing code),
  C (real device binding). Learner asked why not C; AI explained PWA cannot do SIM binding, Indian
  SMS needs DLT registration, synthetic data only. Learner chose simulated C (customer id + one-time
  code delivered to a staff-only fake SMS inbox; push bound to the registered device).
- Learner independently raised that "bank is calling" could alert the scammer; chose lock-screen text
  "Your transfer needs one quick confirmation" (routine wording, no amount, no scam words).
- Accepted AI additions: pywebpush, VAPID key in Secret Manager with URL subject, 5 s push timeout
  and expired-subscription cleanup, 3 devices per customer, localized body text, SMS anti-scam text,
  full-screen mobile layout and icons, customer API left open (documented).
- Implemented (1 Dec 2026, commit 1128004); deployed (kavach-app-00003) and browser-verified at phone
  size; real push verified by the learner on an iPhone (iOS 18.7, home-screen app); Android not yet checked.

## Cloud Run deploy (ticket #15)
- Explained (AI): Cloud Run containers are disposable; local disk (SQLite) is lost on redeploy,
  restart and scale-to-zero; Cloud Storage mounts are unsafe for SQLite; managed DB = rewrite.
- Learner's decision: keep one instance always on (`min-instances=1`) for judging, but run with
  `min-instances=0` during development to save credit; switch before submission.
- Accepted AI additions: asia-south1, app max-instances=1, per-service service accounts, private risk
  service (app-only invoker), 1 vCPU / 1 GiB / cpu-boost, reminder on ticket #14, CI deploy deferred.
- Implemented (1 Dec 2026, commit 015a0ee); deployed live in asia-south1 and browser-verified.

## Staff sign-off (ticket #4)
- Explained (AI): authentication vs authorization, session tokens (signed cookies), what an LLM can do
  (text + tool calls only; identity fixed by code), role check vs confirmation token tradeoffs.
- Demonstrated reasoning: learner separated login (who) from roles (what), proposed a distinct
  limited role for the AI, and chose tokens after the tradeoff table. Gap noted and discussed: a
  prompt "guardrail" is not a control.
- Implemented (1 Dec 2026, commit a8e3ef3): confirmed design built as agreed, plus accepted additions
  (agent roles in code, route/source back-door test, token bound to minting staff, separate derived
  keys, demo password from .env, login limit, cookie flags, staff-only demo reset, customer endpoints
  left open as a documented gap). 52 tests pass; browser-checked teller hold and manager release.

## Walking skeleton (ticket #2)
- Introduced (AI explained): image vs container, compose with two services, `[project.scripts]` entry
  points, uv lockfile, env-var settings and `.env`, two-stage Dockerfile, non-root user, read-only
  credential mount, CI and the four security scanners.
- Demonstrated understanding: none yet.

## Mock core banking (ticket #3)
- Introduced (AI explained): data model, request flow api → service → rules, DB transaction
  commit/rollback, pure-function rules, deterministic trigger vs AI, BankError → HTTP mapping,
  textContent vs innerHTML (XSS), boundary tests through the HTTP API.
- Demonstrated understanding: none yet.

## Client platforms
- Learner decision: customer = PWA on a real phone; tellers/fraud-ops = web console served by the
  deployed backend. Reasoning not stated yet.
- AI explained: PWA = manifest + service worker; HTTPS needed for mic/install; shared backend for phone and
  consoles; iOS push only for installed PWAs (16.4+); OS mic restriction during active calls.
- Learner decision: deploy to Cloud Run early (phone tests the real HTTPS URL); bank call starts with a
  push notification. Reasoning not stated. Confirmed at Design checkpoint (Confirm and continue).
- AI explained: Web Push (VAPID keys, subscription, service worker), permission needs a user tap,
  iOS push only for installed PWAs.

## WhatsApp provider (ticket #9 follow-up, 4 Dec 2026)
- Found: Twilio trial test sender refuses plain text (21654) and trial can't create templates (20003).
  AI added optional Twilio template SIDs, then compared free options: Meta Cloud API test number,
  Telegram, wa.me links, unofficial libraries (ToS ban risk, lotusbail supply-chain attack).
- Learner's decision: Meta WhatsApp Cloud API, with the delivery-status webhook.
- Explained (AI): webhooks; verify-token handshake; HMAC-SHA256 body signatures with constant-time
  compare; out-of-order/duplicate deliveries -> forward-only statuses; ignore inbound messages for
  privacy; answer 200 to signed-but-unreadable updates to stop 7-day retries. ADR 0003.
- Meta developer registration blocked (device-trust check, also on the learner's phone).
- Learner asked whether SMS/email need templates (no). Learner's decision: both SMS (Twilio trial)
  and email (Gmail SMTP). AI: one `deliver` step sends on every live channel, one alert row each;
  optional emails on the join form under invariant 6 (masked, never logged, 24 h deletion). ADR 0004.

## Back-office agent (ticket #12, 6 Dec 2026)
- Learner asked to build the back-office agent and complete #12. The session was compacted before
  the design questions were asked, so the AI chose the recommended options and recorded them for
  the learner to confirm or change:
  - its own signed agent credential (ADR 0005) rather than a Google identity token;
  - data minimisation (no contacts, quotes or transcripts; participants shown as "Demo
    participant");
  - Agent Runtime in us-central1 so the Gemini Enterprise app can be "us" (schedules need a
    multi-region app);
  - Gemini on the global endpoint.
- Built: read-only /api/agent (4 GETs, audited), an ADK agent with 4 read tools, deploy and
  registration scripts, and 17 tests. Found and fixed a vacuous staff-route test (FastAPI 0.165
  wraps included routers). Tested locally with the real model: listed holds, refused a release,
  gave the digest and the trend brief.
- Learner approved both deploys and asked the AI to do the Gemini Enterprise setup in Chrome.
  Deployed: app kavach-app-00020-zbh and Agent Runtime reasoningEngines/8855377864543961088
  (us-central1). The deployed agent answered "show today's Kavach holds" from live data and refused
  a release. The Gemini Enterprise trial started, but creating the app failed: Google requires
  additional account verification (tracking c6947204817362211). Registration and Workflow Builder
  wait on that.
- Concepts to quiz later:
  - why three walls (no tool, GET-only API, separate key) protect the money and the prompt does
    not;
  - why a separate key purpose stops token confusion;
  - why the Gemini Enterprise app's location limits the agent's region.
- Follow-up (6 Dec 2026): learner asked to bring the agent into the bank's app. Learner's
  decisions: a staff console panel, not the customer app (the agent reads every customer's cases),
  and calling the deployed Agent Runtime agent rather than running it inside the app. Built Ask
  Kavach:
  - a side panel;
  - POST /api/staff/assistant, which calls the REST :query and :streamQuery endpoints;
  - one agent session per staff member, with each question audited;
  - a safe Markdown renderer, with case-id links.

  Turned thinking off (38 s down to 8–15 s). Verified in headless Chrome against the deployed
  agent: answers, follow-up, refusal, Escape, no console errors.
- Concept to quiz later: why the session's user id must come from the server-side session, not
  from the browser.

## Tracing (ticket #11 follow-up, 6 Dec 2026, overnight while the learner slept)
- The learner asked the AI to finish pending issues overnight; no checkpoint was possible, so the AI
  chose and records here for review:
  - KAVACH_TRACING = "" | console | cloud; cloud uses ADK's own Telemetry API exporter
    (get_gcp_exporters) plus opentelemetry-exporter-otlp-proto-http;
  - one Kavach span per check (`voice_check`, ids + outcome only); ADK and the A2A SDK's plugin make
    the rest, and the A2A plugin joins app and risk spans into one trace;
  - ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS forced false (invariant 6: no names or words in traces).
- Verified locally with the console exporter (call and tap check). Cloud Trace not yet live: the
  IAM grant was blocked by the auto-mode guard; the learner runs gcp-setup.sh, then deploy.sh.
- Concepts to quiz later: what a span and a trace are; how `traceparent` joins two services; why
  observability data is also personal data.

## Insights and the morning digest (ticket #12 follow-up, 6 Dec 2026)
- The learner asked for a daily digest and an Insights UI with statistics by week, month and
  year: graphs, hotspots, pie charts and animation. Learner's decisions: seed synthetic history;
  the digest as a card in the console; "the agent writes, code counts"; hotspots as a day × hour
  heatmap, a branch and city ranking, and an India map by state. The AI used a tile map (no map
  file download without permission).
- The AI chose and records here for review:
  - KPIs compare complete days only. The learner then changed this: compare this period so far
    with ALL of the last period. Counts are shown as a share of last period's total, in neutral
    colour; rates and medians compare directly;
  - Cloud Scheduler at 9:00 IST with an OIDC token checked in the app;
  - the `synthetic_history` setting, off in tests;
  - live cases counted at the demo branch;
  - chart palettes validated with the dataviz script; the first palette failed and was re-picked.
- Verified: 380 tests pass. Headless Chrome at 1280, 1024, 768 and 390 wide: no overflow and no
  console errors; tooltips, keyboard, filters, table views and Generate now all work. Generate now
  was tested against the deployed agent. Learning note 16.
- Not yet live: the learner runs scripts/schedule-digest.sh and deploys.
- Concepts to quiz later: fair comparisons (complete days); OIDC audience and email checks; why
  the agent gets formatted facts; one colour, one meaning.

## Security audit and simplification pass (ticket #14, 6 Dec 2026)
- The learner chose a focused audit in this session. The AI read every trust boundary and wrote a
  ranked report (6 findings); the learner chose to fix 1, 2, 3 and 5, plus option A for 4, and to
  document 6. For finding 3 the AI recommended keying by username and address; the learner's reply
  accepted the recommended set.
- Fixed: the join limit now uses the real client address (last X-Forwarded-For entry; on Cloud Run
  every request came from 169.254.169.126, seen in live logs); participant ids carry 64 random
  bits; sign-in lockout counts per username and address; the 9:00 job also deletes expired
  participants; one shared `run` helper instead of three copies.
- Documented, not fixed: sign-out does not end the session on the server; three smaller issues.
- Verified: 383 tests pass, ruff clean. Not yet live: needs a deploy (resets demo data).
- Concepts to quiz later: trusting the last X-Forwarded-For entry; id entropy against guessing;
  lockouts as denial of service; why Cloud Run cannot rely on timers.
