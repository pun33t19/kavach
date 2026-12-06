# 17 · Security audit and simplification pass

Ticket: #14 · Phase 5

## What we did

We did a focused audit. We read every place where a request from outside reaches the bank:

- staff sign-in and sessions;
- confirmation tokens, holds and releases;
- device registration and its one-time codes;
- the "join as yourself" form and the public customer routes;
- the Meta webhook, the Cloud Scheduler job and the back-office agent's credential;
- the voice WebSockets;
- how the pages put text on screen.

We kept what held up and fixed four problems. We also merged one piece of copied code.

**Files changed:**

- `bank/staff_api.py`: one shared `run` helper, the new `client_ip`, and the sign-in limit keyed by
  username and address.
- `bank/device_api.py` and `bank/api.py`: their copies of `run` are deleted, and the join limit
  uses `client_ip`.
- `bank/protect.py`: participant ids now carry 64 random bits.
- `bank/insights_api.py`: the 9:00 job also deletes expired participants.
- Four new tests in `test_protect.py`, `test_staff_signoff.py` and `test_insights.py`.

## Your decisions

| Question | You chose |
|---|---|
| How deep an audit | Focused, in this session |
| What to fix | 1, 2, 3 and 5, plus option A for 4 |
| Sign-in limit key | Username and address together |
| Deleting participants on quiet days | Option A: the 9:00 job also deletes them (up to 48 h) |

## What we found and fixed

### 1. On Cloud Run, the join limit was shared by everyone

The "join as yourself" form allows 10 attempts per address per hour, so one person cannot use it
to send real WhatsApp messages or SMS to strangers. The code took the address from
`request.client.host`.

On Cloud Run that is never the visitor's address. Every request reaches the container from Google's
front end at `169.254.169.126`, which we saw in the live access logs. So the limit really meant 10
joins per hour for the whole room. On Demo Day the 11th person would have seen "Too many attempts".

**Fix:** `client_ip(request)` in `staff_api.py`. Google's front end adds the real address as the
**last** entry of the `X-Forwarded-For` header. Anything a visitor sends in that header ends up
before it. So the last entry can be trusted and the first entry cannot. Locally there is no front
end, so the function falls back to the direct connection's address.

Why not let uvicorn read the header (`--forwarded-allow-ips "*"`)? With every proxy trusted,
uvicorn takes the leftmost entry. That is the one the visitor wrote, so anyone could dodge the
limit by sending a fake address.

### 2. Participant ids could be guessed

A participant's id was `J-` plus 6 hex digits, which is 16.7 million possible values. The customer
routes need no sign-in; this is a documented gap of the demo. So the id was the only key to:

- `GET /api/customers/{id}`, which returns the person's real name and their contact's real name;
- `POST /api/transfers`, which rings the person's real phone.

With 5 people joined, a script that tries ids would find one after about 1.7 million requests, a
few hours of work.

**Fix:** `J-` plus 16 hex digits, which is 64 random bits. With 5 people joined, guessing now takes
about 2 × 10¹⁸ requests. The customer app keeps the id in memory and nobody ever types it, so no
screen changes.

### 3. Anyone could lock staff out

After 5 wrong passwords in 5 minutes, sign-in was blocked for that **username**. The usernames
`teller`, `manager` and `fraudops` are in the README. So anyone could keep the manager out with 5
requests every 5 minutes.

**Fix:** failures now count per username **and** address. A stranger's wrong passwords block only
the stranger. The trade-off: someone guessing from many addresses gets 5 tries per address every 5
minutes. The real defence is the staff password in Secret Manager, so keep it long and random.

### 4. On quiet days, participants could stay longer than 24 hours

Expired participants are deleted by a housekeeping step (`scheduler.tick`). It runs only when the
staff console or a phone polls the app; Cloud Run gives the container no CPU between requests, so
a timer cannot be trusted. After Demo Day nobody polls. With one instance kept alive, the SQLite
file and the real names in it could stay for days.

**Fix (your option A):** the 9:00 Cloud Scheduler job now also runs
`protect.purge_participants`. On a quiet day a participant is gone within 48 hours at most. While
anyone uses the demo, they go at the next poll after their 24 hours, as before.

### 5. Three copies of one helper

`api.py`, `device_api.py` and `staff_api.py` each had the same `run`. It runs one bank operation in
one database transaction and turns a `BankError` into an HTTP error. Now only `staff_api.run`
exists, and the other two routers import it. They already imported `Staff` from there, so no
import cycle appears. This removed 14 lines.

## What we checked and kept

- **Tokens:** each kind (staff session, confirmation, device, registration code, agent) is signed
  with its own key derived from `KAVACH_SIGNING_KEY`. So one kind cannot be passed off as another.
- **Holds:** a confirmation token is single-use, has a short expiry, and is bound to the staff
  member, case, action and role. The role is checked when the token is made and again when it is
  used.
- **Release:** it needs a manager or fraud-ops officer and a written reason.
- **Registration codes:** 6 digits, 5 wrong tries per code, 5 codes per customer per 10 minutes,
  and stored only as a keyed hash.
- **Push:** subscription URLs must belong to a known push service, so the server cannot be made to
  call arbitrary addresses.
- **Meta webhook:** an HMAC signature of the exact body is checked before the body is parsed.
- **Scheduler job:** a Google-signed identity token with the right audience, a matching email, and
  `email_verified`.
- **Agent:** a bearer credential that is accepted only on read-only GET routes.
- **Pages:** no `innerHTML` anywhere; all text goes in through `textContent`.
- **Secrets:** all of them come from Secret Manager (checked on the live service, by name only).
- **Cookies:** `httponly`, `samesite=strict`, and secure in production.
- **Logs:** no phone numbers or email addresses are logged.

## What we did not fix, and why

- **Signing out does not end the session on the server.** The cookie is deleted in the browser,
  but a copied cookie stays valid until it expires. Copying it is hard, for three reasons:
  - it is `httponly`, so page scripts cannot read it;
  - it is `samesite=strict`, so other sites cannot send it;
  - it is secure, so it never travels over plain HTTP.

  Ending sessions on the server needs a session table and a lookup on every request. A real bank
  needs that; this demo does not.
- **The customer routes need no sign-in.** This is the known gap from note 03. The long random
  participant id is now what keeps real people's records private.
- **Three smaller issues:**
  - The webhook reads a chunked body before checking its size. Cloud Run already caps request
    bodies at 32 MiB.
  - The rate-limit memory keeps one empty list per address it has seen. The memory is tiny.
  - A failure to fetch Google's public keys returns 500 instead of 401.

## How to verify

1. Run `uv run pytest`: 383 pass. The new tests are:
   - `test_join_limit_counts_the_address_cloud_run_adds`: 10 joins from one address, then a 429,
     even with a fake first entry; another address still gets in; ids match `J-` + 16 hex;
   - `test_a_strangers_wrong_passwords_never_lock_out_staff`;
   - `test_the_scheduler_deletes_participants_on_a_quiet_day`.
2. After deploying, run `curl -s -o /dev/null -w "%{http_code}\n" $APP/api/customers/J-000000`. It
   should print 404, and the app logs still show `169.254.169.126` for every request. This
   confirms why finding 1 mattered.

## Concepts to quiz later

- Why is the **last** `X-Forwarded-For` entry trustworthy on Cloud Run, and the first one not?
- How many bits does an id need when it is the only thing protecting a record? Work out 24 bits
  against 64 bits at 200 requests a second.
- Why does a lockout keyed only by username turn a security control into a denial of service?
- Why can't a Cloud Run container rely on a timer, and what else can trigger deferred work?
