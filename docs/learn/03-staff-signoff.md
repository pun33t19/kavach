# 03 · Staff sign-off: sign-in, case queue and token-gated holds

Ticket: #4 · Phase 1

## What we built

Mandatory staff sign-off, end to end:

- **Staff sign-in.** Three seeded demo staff: `teller` (Meera Iyer), `manager` (Arjun Mehta, branch
  manager) and `fraudops` (Farah Khan, fraud-ops officer). One shared demo password from
  `KAVACH_DEMO_STAFF_PASSWORD`.
- **Cases.** Every flagged transfer now opens a case that appears in the staff console queue.
- **Holds behind two locks.** A hold or release needs both a signed-in staff member with the right
  role *and* a single-use confirmation token minted for that exact case and action.
- **Release rules.** Only a branch manager or fraud-ops officer can release a hold, and only with a
  written reason (at least 10 characters). Releasing executes the transfer.
- **Audit log.** Every case event names who did it: the risk rules that opened the case, the staff
  member who held it, the one who released it and why.
- **Staff console** at `/staff/`: sign-in, queue, case card, Confirm hold, Release with reason, action
  log. Plain styling; the design pass is ticket 12.

## The design (your decisions)

| Decision | What it means in code |
|---|---|
| Staff authenticate with their own login; the server assigns roles | `staff` table with one row per person; the role comes from the database, never from the browser |
| The AI gets its own limited role, fixed at the start, enforced strictly | `AGENT_ROLES` in `security.py`; no agent role appears in `ACTION_ROLES`; agents get no tool that reaches the hold executor |
| Public demo with demo staff logins for judges; bank SSO in production | Login page is public; everything else under `/api/staff` needs a session |
| Keep confirmation tokens on top of role checks | `mint_token` → `place_hold` / `release_hold`, see ADR 0002 |

## How a hold flows

```
Customer app                Core banking                       Staff console
------------                ------------                       -------------
POST /api/transfers  ──►  risk rules flag it
                          transfer: cooling_off
                          case: open  ── audit: case_opened ──►  queue shows the case
                                                                 staff clicks "Confirm hold"
                          POST /cases/{id}/tokens   ◄──────────  1. ask for a token
                          checks session + role
                          returns signed token (120 s)  ──────►
                          POST /cases/{id}/hold     ◄──────────  2. send the token back
                          hold executor:
                            verify signature, expiry,
                            case, action, staff, role,
                            mark token used
                          case: hold_confirmed
                          transfer: held  ── audit: hold_confirmed (Meera Iyer, teller)
```

Release is the same two steps with `action: "release"` plus a reason. The executor then sets the case
to `released`, the transfer to `executed`, and moves the money.

## How it works

### 1. Sign-in and the session cookie (`staff_api.py`, `security.py`)

- Passwords are stored as **scrypt hashes** (`hash_password`), never in plain text. scrypt is slow on
  purpose, so guessing is expensive even if the database leaks.
- On a successful sign-in the server sets a cookie `kavach_staff` containing
  `{"typ": "session", "sub": "S001", "role": "teller", "exp": ...}` plus an HMAC signature.
- **HMAC** (hash-based message authentication code) is a fingerprint of the data made with a secret
  key. Change one character of the cookie and the fingerprint no longer matches, so the server rejects
  it. Nobody without `KAVACH_SIGNING_KEY` can make a valid one.
- Cookie flags: `HttpOnly` (page scripts cannot read it), `SameSite=Strict` (other sites cannot make
  your browser send it), `Secure` when `KAVACH_COOKIE_SECURE=true` (only over HTTPS; turned on for
  Cloud Run in ticket 02b).
- `current_staff` runs before every staff route. It checks the signature, checks the role is a staff
  role, **then re-reads the staff row from the database** and requires the role to match. So a forged
  or stale claim ("S001 is fraud_ops") fails even if it were signed.
- Five wrong passwords for one username in five minutes return `429 Too Many Requests`.

### 2. Confirmation tokens (`holds.py`)

`mint_token` refuses roles not allowed for the action (`ACTION_ROLES`), then signs:

```json
{"typ": "confirm", "jti": "<random id>", "staff_id": "S002", "role": "branch_manager",
 "case_id": "K-1a2b3c4d", "action": "release", "exp": 1764567890}
```

`_redeem` (called by the executor) refuses the token if any of these fail, in this order:

1. the signature is wrong, the token has expired, or it is not a confirmation token;
2. it was issued for a different case or action;
3. it belongs to a different staff member than the one signed in;
4. the role it was minted for, or the staff member's current role, is not allowed this action;
5. its `jti` is already in `used_tokens` (single use).

Sessions and tokens use **different keys**, both derived from `KAVACH_SIGNING_KEY` with
`derive_key(key, purpose)`. That is why a session cookie pasted in as a token is refused.

### 3. The hold executor (`place_hold`, `release_hold`)

The only functions that change a case or put a transfer into `held`. Each redeems a token first, then
checks the state machine (`open` → `hold_confirmed` → `released`), updates both rows and writes an
audit entry, all in one database transaction. If anything fails, the whole transaction rolls back,
including marking the token used.

### 4. Why the AI cannot hold money

A language model cannot run code. It can only produce text and ask for one of the tools we give it.
So "the AI cannot hold money" is guaranteed by three things in code, not by its prompt:

- **No tool:** the voice agent (ticket 06) and back-office agent (ticket 11) get no tool that calls
  the hold executor or the staff API.
- **Fixed role:** each agent's role (`voice_agent`, `back_office_agent`) is set by our code when the
  agent is built. The model never supplies an identity, and agent roles appear nowhere in
  `ACTION_ROLES`. Even a validly signed credential carrying an agent role is refused (tested).
- **No back door:** `test_only_the_staff_api_reaches_the_hold_executor` scans the source and fails if
  any module other than `holds.py` / `staff_api.py` calls the executor or writes case state.

A prompt instruction like "never place holds" would be a request a scammer could argue with. Code
cannot be argued with.

## Tests (`tests/test_staff_signoff.py`, 29 tests)

| Area | What is proven |
|---|---|
| Cases | A flagged transfer opens one case with a `case_opened` audit entry; an ordinary transfer opens none |
| Sign-in | Correct login returns role and allowed actions with HttpOnly + SameSite=Strict cookie; wrong password 401; sixth try 429; no configured password = sign-in off |
| Sessions | Every staff route returns 401 without a session; a tampered cookie or one signed with another key is refused (with a positive control proving the header is sent) |
| AI roles | Validly signed credentials with `voice_agent` or `back_office_agent`, or a teller claiming `fraud_ops`, cannot mint |
| Tokens | Missing, garbage, expired, replayed, other-case, other-action, other-staff, wrong-role tokens and a session cookie used as a token are all refused, and state is unchanged |
| Release | Teller cannot release; empty or short reason is refused; manager release executes the transfer, moves the money and logs the reason with the staff name |
| State machine | Cannot release an open case or hold twice |
| No back door | Only `holds.py` and `staff_api.py` reach the executor |

Plus `/api/demo/reset` now needs a staff session (tested).

## Known gaps (deliberate, for the demo)

- **Customer endpoints have no login.** Anyone can create transfers for the five synthetic customers.
  Acceptable for a demo with synthetic data; a real bank app would authenticate the customer.
- **One shared demo staff password.** Production would use the bank's single sign-on.
- **UPI release** executes the payment directly. Ticket 08 changes it to "customer may retry".
- **The signing key lives in the same process as the agents.** See ADR 0002 for why that is the
  honest limit of the token, and what production would do.

## How to verify

```bash
uv run pytest -q                      # 52 tests pass
uv run kavach                         # reads .env; open http://localhost:8080/staff/
```

1. In the customer app (`/customer/?customer=C001`), close Mr. Sharma's ₹8,00,000 FD. It pauses.
2. Sign in to `/staff/` as `teller` (password from your `.env`). Open the case and click
   **Confirm hold**. The action log names Meera Iyer. There is no release option.
3. Sign out, sign in as `manager`, open the case, write a reason and click **Release hold**. The case
   shows Released and the log shows Arjun Mehta and your reason.
4. `curl -i localhost:8080/api/staff/cases` without a cookie returns 401.

## Concepts to remember

- **Authentication** (who are you?) vs **authorization** (what may you do?).
- **HMAC-signed token**: readable by anyone, unforgeable without the key.
- **Key separation**: one secret, a different derived key per purpose.
- **Single-use + short expiry + binding** turns "a staff member clicked" into proof of one decision.
- **Enforce in code, not in prompts**: tools and roles bound by code are the real guardrail.
