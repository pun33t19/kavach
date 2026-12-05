# Kavach

Bank-side voice agent that stops "digital arrest" scams before the money leaves. Built for the
Build with Google Gemini hackathon (PS03: Customer & Frontline Voice Agents). Prototype due 6 Dec 2026,
target ready 5 Dec 2026.

## Commands

- Run everything: `docker compose up --build` (app on http://localhost:8080)
- Run locally without Docker: `uv run kavach` (app) and `uv run kavach-risk` (risk specialist, A2A)
- Tests: `uv run pytest`
- Lint and format: `uv run ruff check . && uv run ruff format --check .`
- Deploy to Cloud Run (project `kavach-godofcode`, `asia-south1`): `scripts/gcp-setup.sh` once, then
  `scripts/deploy.sh`. Before submission: `MIN_INSTANCES=1 scripts/deploy.sh`. Redeploys reset data.

## Non-negotiable safety invariants

These come from the judges' feedback and the submission. Never weaken them, and add a test whenever
code touches them.

1. **The AI never moves, holds, releases or blocks money.** Only a signed-in staff member (teller,
   branch manager or fraud-ops officer) can confirm a hold or release one. The voice agent has no
   tool that can do this; holds execute only with a staff-minted confirmation token.
2. **Releasing a hold needs a manager or fraud-ops officer and a written reason.** Every staff action
   is in the audit log with the staff member's identity.
3. **Kavach never submits a 1930 / cybercrime.gov.in complaint itself.** It prepares a pre-filled
   packet; a person submits it.
4. **No raw audio is stored.** Cases keep risk signals and short evidence snippets, not recordings.
5. **Consent first.** The spoken consent line runs before any analysis. If the customer declines,
   the check goes to staff for manual verification and the money stays paused.
6. **Synthetic data and public advisories only**, with one exception: a person may opt in to join the
   demo as themselves (name, mobile number, optional email, language, age, trusted contact's name,
   number and optional email, and optionally what they are to that contact, from a fixed list). That
   needs an explicit consent checkbox; numbers and email addresses are masked in every UI and never
   logged; their records are deleted on demo reset and automatically after 24 hours. Only these people get real WhatsApp, SMS or email messages. No real bank-customer
   data, no employer data or code.
7. **Every risk flag cites an advisory** from the advisory corpus; flags without a valid citation are
   rejected in code.

## Working conventions

- One ticket at a time, one commit per ticket (Conventional Commits). Ask before any `git push`.
- Every finished ticket gets a learning note in `docs/learn/` explaining what was built, why, how it
  works and how to verify it, written for a developer new to ADK and the Live API.
- Verify ADK and Gemini APIs against the installed package source or official docs, not memory:
  ADK 2.x differs from 1.x.
- Keep it simple: prefer the standard library and one obvious way. No abstraction without a second
  caller.

## Agent skills

### Issue tracker

Issues and the spec live in GitHub Issues on `pun33t19/kavach` (private), via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`), plus `spec` and `phase-1`..`phase-5`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
