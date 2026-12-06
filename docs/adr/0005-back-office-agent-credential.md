# 0005 · A signed, read-only credential for the back-office agent

Status: accepted (6 Dec 2026, ticket #12). Builds on ADR 0002.

## Context

The back-office agent runs on Agent Runtime and answers the fraud team in the staff console (Ask
Kavach; Gemini Enterprise was planned too, then dropped on 6 Dec 2026). It
needs case data from the Kavach app, a public Cloud Run service. Staff routes take a signed-in
person's session cookie, and holds and releases need a confirmation token. The agent must be able
to read cases and nothing more (invariant 1).

## Decision

Give the agent its own bearer credential, signed with HMAC under a separate derived key (purpose
`kavach/back-office-agent/v1`). Its payload is `{"typ": "agent", "role": "back_office_agent", "iat",
"exp"}`, valid for 30 days.

- Only the four GET routes under `/api/agent` accept it. They read; they never write.
- The key is separate, so no staff session, confirmation token or device cookie passes as this
  credential, and this credential passes as none of them.
- `kavach-agent-token` mints it into a pipe and refuses to print it to a terminal.
  `deploy-agent.sh` writes it to Secret Manager. Only the agent's service account can read it, and
  Agent Runtime mounts it as an environment variable.
- Every read is audited with the agent role.

## Alternatives

- **A Google identity token from the agent's service account,** verified by the app. There is no
  secret to store or rotate. Rejected for now: it depends on Agent Runtime issuing identity tokens
  for a custom service account, which we could not test before the deadline. It is the better
  long-term choice.
- **A staff account for the agent.** Rejected: an agent must never hold a staff role.

## Consequences

- One more secret, `kavach-agent-token`. It expires, so a new deploy-agent run makes a new one.
- Rotating `KAVACH_SIGNING_KEY` cancels it, along with every staff session.
- There is no per-credential revocation list. A leaked credential reads cases until it expires,
  or until the signing key is rotated.
