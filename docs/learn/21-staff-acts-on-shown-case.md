# 21. The staff console acts on the case it shows

## What changed

Every button on the staff console's case card (Confirm hold, Release, Acknowledge, Alert trusted
contact, Send 1930 packet, the counter check and "Customer is on a call") now acts on the case
that is on screen. Before, they acted on the case the teller last *clicked*, which was not always
the one on screen.

## Why

The end-to-end test on 12 December found two ways the screen and the buttons could disagree.

1. **A slow refresh lands late.** The console refreshes the open case every 5 seconds. If that
   request for case A was still in flight when the teller clicked case B, B rendered first and
   then A's late answer painted A over it. The screen showed A; the buttons acted on B.
2. **Tapping while a case loads.** After a click on B, A stayed on screen until B arrived. A tap
   on Hold in that moment held B, a case the teller had not read yet.

Invariant 2 says a release needs a manager and a written reason, and every action is audited with
the staff member's name. That only means something if the person acted on the case they read. A
manager releasing the wrong customer's money, with a reason written for someone else, is exactly
the mistake the audit log is meant to rule out.

## How it works

`staff.js` keeps two ids instead of one:

| Variable | Meaning |
|---|---|
| `selectedCaseId` | the case the teller last clicked (the queue highlights it; the refresh fetches it) |
| `shownCaseId` | the case on screen; set only by `renderCase` |

Two rules make them agree:

- **`renderCase` drops answers for other cases.** If a response is for a case other than
  `selectedCaseId`, it is ignored. A late refresh can no longer paint over the newer case.
- **Every action reads `shownCaseId`.** `confirmed` (token, then action), `protectAction`,
  `markOnCall` and `startCounterCheck` take the id once, at the start, from what is on screen.
  The token is minted for that case and used on that case, even if the teller clicks elsewhere
  while the request runs.

The release reason box is cleared when a different case is rendered, not on the click, so a
reason typed for one case is never sent with another.

The server already binds each confirmation token to one case, one action and one staff member, so
it could never mix two cases within one action. It cannot know which case the person was looking
at; only the page can.

## Trade-off

There is no automated test: the repository has no JavaScript test setup, and adding one for a
single file would be more machinery than the fix. The check is a browser script (below) that
delays one network response to force each race.

## How to verify

Run the app locally, create a few paused transfers (for example "Close FD early" for C001 to
C004), and sign in to `/staff/` as `manager`.

1. Open a case, hold it, type a release reason, open another case: the reason box is empty. Go
   back, release with a reason: the action log shows the release on the case on screen.
2. To force race 1, slow down the case request in DevTools (Network, throttling or a request
   override), wait for the 5-second refresh to start, then click another case. The screen ends on
   the case you clicked, and Confirm hold acts on it.
3. To force race 2, slow down the request for case B, click B, and tap Confirm hold while A is
   still shown. The action log of A records the hold; B is unchanged.
