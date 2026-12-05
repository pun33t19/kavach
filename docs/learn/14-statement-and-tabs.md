# 14 · Tab bar and account statement

Ticket: follow-up to #13 · Phase 5

## What we built

- **A floating tab bar** at the bottom of the customer app (a glassy capsule of round buttons; the
  current section is a teal pill with its name, styled after your reference): **Home** (balance, fixed
  deposits, recent activity), **Send** (bank transfer and Add a payee), **UPI** (Pay by UPI) and
  **Statement**. The long single home screen is now four short ones.
- **An account statement**: every payment of the registered customer, newest first, grouped by
  day, with money in shown in green with a plus sign. Payments that Kavach paused, that staff held,
  or that the bank stopped for a safety check are on it too, greyed, with a note that says so.
- **A few weeks of past entries** for every demo customer (pension or salary, an electricity bill,
  UPI to the milk shop, FD interest), so a freshly reset customer's statement looks real.
- **Staff hint**: under Confirm hold, a line explains how a genuine customer's money goes ahead
  (confirm the hold, then a manager or fraud-ops officer releases it with a reason).

## The design (your decisions)

| Decision | Why |
|---|---|
| **Bottom tab bar, not a hamburger menu** | iOS and most Indian banking and UPI apps use one; every section stays one tap away and visible, which matters for older customers |
| **Four tabs: Home, Send, UPI, Statement** | One job per screen; Add a payee sits with Send because a payee is only needed to send |
| **Seed past history** | An empty statement after every demo reset would look unfinished |
| **Staff hint, not a new money path** | A text line has no risk to the safety rules on deadline day; a direct "let it go ahead" for seniors can come later |

## How it works

**The data.** Every money movement the demo makes is already a row in `transfers`, whatever its
state (executed, paused, held, declined), including the UPI history the demo panel seeds. The past
entries live in a separate table, `statement_history`:

```sql
CREATE TABLE statement_history (  -- synthetic past entries for the statement only
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, at TEXT NOT NULL,
    title TEXT NOT NULL, channel TEXT NOT NULL, amount INTEGER NOT NULL  -- + in, - out
);
```

Why a separate table and not more rows in `transfers`: the UPI rules count earlier payments in
`transfers` ("a third ₹90,000+ payment in 48 hours"). Past entries stored there would trip rules
nobody asked for. Kept apart, they can only ever be displayed. A test proves it:
`test_past_entries_never_count_towards_a_rule`.

`service.statement()` merges the two lists, newest first. Each transfer gets a title from its kind
and payee ("To Raju milk", "FD closure, to Electricity board"), a sign (an FD closure into savings
is money in; everything else is money out), and, unless it executed, a customer-facing note from
`STATEMENT_STATUS` ("Paused for a safety check", "Held by your bank", ...).

**Who can read it.** `GET /api/devices/me/statement` takes the customer from the phone's signed
device cookie, never from the URL. A phone registered as C001 cannot ask for C002's statement,
because there is no customer id to change. (The older `/api/customers/{id}` endpoint has no login,
a known demo gap; the statement does not repeat it.)

**Invariant 6.** People who join as themselves get synthetic past entries too, with no real name in
them (not even their trusted contact's), and `statement_history` is in the list of tables the
24-hour purge empties. The purge test checks it.

**The tab bar.** It is a `<nav>` of four buttons; the current one has `aria-current="page"`, which
screen readers announce as "current page". The round buttons show only an icon, so each button has
an `aria-label` with its name. `show()` hides the bar on any screen that is not one of the four
tabs, so the pause screen, the call and the outcome still take the whole phone. The phone frame
became a flex column and the bar has `margin-top: auto; position: sticky; bottom: 16px`: while you
scroll it floats over the content (the glass is `backdrop-filter: blur()`), and at the end of a
screen it settles below the last item instead of covering it. On an iPhone,
`env(safe-area-inset-bottom)` keeps it above the home indicator.

**Motion.** The screens themselves switch instantly, as on iOS: a tab is tapped many times a day,
and an entrance animation each time would feel slow. The bar does the moving, with transform and
opacity only:

- the pill is one fixed width for every section, so the capsule never changes size;
- the teal fill grows in (scale 0.8 to 1) and the name fades in from the left;
- the round buttons slide to their new places with **FLIP**: measure each button's position,
  move the pill, measure again, then animate each button from the old position to the new one
  with `element.animate()` (`translateX`), so nothing jumps;
- hover (mouse only): a round button lifts 2px and fills mint; a press shrinks it slightly.

With reduced motion the pill and name only fade, and nothing lifts or slides.

## How to see it

1. Customer app, register as C001: the tab bar, and Recent activity on Home.
2. Statement: four weeks of entries; the balance has not changed.
3. Demo panel, Seed UPI history: the two ₹95,000 payments appear on the statement.
4. Close the FD: the tab bar leaves with the pause screen; back on Statement the closure is grey with
   "Paused for a safety check".

## Checks

- Tests: `tests/test_statement.py` (needs a registered phone; seeded history; paused and executed
  states; demo UPI history; only the phone's own customer; past entries never trip a rule) and the
  participant purge test; 330 passed.
- Browser, floating bar (375 and 1280): the capsule is 330px on every tab and the pill 144px; hover
  lifts 2px and fills mint; at the end of the statement the bar sits below the last entry.
- Browser (headless Chrome at 375 x 812 and 1280 x 900): the bar is hidden on sign-up and on the
  pause screen and back afterwards, tab switches are instant, the bar stays at the bottom edge when
  the statement scrolls, keyboard Tab shows the focus ring on the bar, and the incoming-call flow
  still passes end to end. No console errors or warnings.
