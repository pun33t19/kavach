# 0002 · Confirmation tokens on top of role checks for holds

Status: accepted (1 Dec 2026, ticket #4)

## Context

The judges asked that teller / fraud-ops sign-off stays mandatory, and the spec says the AI must be
technically unable to hold or release money. Staff sign in and the server assigns their role. The
voice agent and back-office agent run in the same application, so the guarantee must come from code,
not from instructions in a prompt.

A role check alone (the server checks the signed-in person's role on each hold or release request)
already stops the AI, because agents have no staff session and no tool that reaches the hold executor.

## Decision

Keep role checks **and** require a confirmation token for every hold and release. A token is minted by
a signed-in staff member for one case and one action (`hold` or `release`), carries their staff id and
role, expires after 120 seconds, and can be used once. The hold executor (`place_hold`,
`release_hold`) refuses to run without a valid token.

## Consequences

- A double-click or a replayed request cannot act twice; a token cannot be moved to another case,
  another action or another staff member's session.
- Every executed hold or release is tied to one explicit staff decision, which is what the audit log
  records.
- About one module and a dozen tests of extra code.
- Honest limit: tokens do not protect against malicious code *inside* our own process, which could
  read the signing key. That boundary is held by the agents' tool lists and by
  `test_only_the_staff_api_reaches_the_hold_executor`, which fails if any other module calls the
  executor or edits case state. A production bank would keep the signing key in a separate service
  that agents cannot reach.
