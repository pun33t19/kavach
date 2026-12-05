# Project Map

## Purpose
Kavach: bank-side voice agent that notices a customer being coached by a "digital arrest" scammer at
the moment money moves, and lets bank staff hold the money. Hackathon prototype (PS03), due 6 Dec 2026.

## Requirements
- Spec: GitHub issue #1; tickets #2–#14.
- Judges' feedback: pass^5 accuracy in 5 languages under call noise; live 1930 / WhatsApp alert flows;
  teller / fraud-ops sign-off mandatory.
- One-command start (`docker compose up --build`); synthetic data only; no raw audio stored.

## Components
Implemented (tickets #2, #3):
- App service: `src/kavach/app.py` (FastAPI; `/health`, `/api/config`, static pages).
- Settings: `src/kavach/config.py` (env vars `KAVACH_*`).
- Mock core banking: `src/kavach/bank/store.py` (SQLite schema + seed), `rules.py` (3 pure risk rules),
  `service.py` (transfers, payees, pause answer), `api.py` (HTTP routes).
- Customer app + pause screen: `src/kavach/web/static/customer/`; demo panel `web/static/demo/`.
- Risk Specialist service stub: `src/kavach/risk_service.py` (`/health` only).

Planned in tickets, not implemented: staff sign-off and cases (#4), Cloud Run early deploy (#15),
PWA + push (#16), Risk Specialist agent over A2A (#5),
live voice check (#6), branch (#7), UPI (#8), alerts/1930 (#9), eval (#10), Model Armor/memory (#11),
Cloud/Gemini Enterprise (#12), design (#13), cleanup (#14).

## Main Flow
Implemented:
customer app --POST /api/transfers--> service.create_transfer --rules.evaluate--> 
  no rule fired: state executed, balances change
  rule fired:    state cooling_off (UPI: declined_pending_verify) --> pause screen --POST pause-answer--> stored
Not yet: what happens to a cooling_off transfer after that (?) — tickets #4–#6.

## Client platforms (chosen, not implemented)
- Customer: PWA on a real phone (needs HTTPS, mobile layout, manifest + service worker).
- Teller / fraud-ops / manager: web console served by the deployed backend.
- Chosen: deploy to Cloud Run early (ticket #15, after #4); bank call starts with a Web Push notification
  opening the in-app call screen (ticket #16, before voice check #6).
- AI additions approved at Design checkpoint: "Allow alerts from my bank" tap-to-permit step; in-app banner
  fallback when notifications are off; VAPID private key in .env locally / Secret Manager when deployed;
  demo-panel test notification.

## Data and Trust Boundaries
- SQLite file (`KAVACH_DB_PATH`, Docker volume `kavach-data`).
- Customer endpoints have no login (demo surface); they cannot touch holds or cases (none exist yet).
- gcloud ADC mounted read-only in Docker; not used by any code yet.

## Build and Deployment
- `docker compose up --build` (app :8080, risk :8081); `uv run pytest`; `uv run ruff check .`
- CI: `.github/workflows/ci.yml`, `security.yml`. Not pushed yet.

## Unknowns
- How staff authenticate and how holds are authorised (#4): not designed.
- Voice agent, Risk Specialist, A2A wiring, alert provider, deployment shape: proposed in spec only.

## Staff sign-off (ticket #4, implemented)
- `bank/security.py`: password hashing, HMAC sign/unsign, roles (STAFF_ROLES, AGENT_ROLES, ACTION_ROLES).
- `bank/holds.py`: cases, confirmation tokens, hold executor (only code that changes a hold).
- `bank/staff_api.py`: /api/staff routes; `current_staff` guards every route but login/logout/session.
- Tables: staff, cases, audit_log, used_tokens. Console at /staff/.
