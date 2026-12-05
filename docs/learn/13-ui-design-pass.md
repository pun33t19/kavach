# 13 · UI design pass: one calm teal system

Ticket: #13 · Phase 5

## What we built

A new look for every screen, with the same behaviour underneath:

- **Landing page (`/`)**: the name, one sentence, and three doors: the customer bank app, the staff
  console and the demo panel.
- **Customer app**: the savings balance on a deep-teal card, fixed deposits and "Add a payee" in mint
  wells, and the paused screen with the amount set large. On a desktop the app sits in a phone frame
  that scrolls inside itself, like a real phone.
- **Staff console**: the queue in a mint side panel, the open case as one card that reads top to
  bottom: facts, why it was flagged, the Kavach check, the decision, the action log.
- **Demo panel**: the levers on the left (bank call, counter, UPI history, reset), what the phones
  would receive on the right (SMS inbox, messages, scenarios).
- **1930 packet**: the same tokens, still printable.

## Concept: design tokens

Every colour, font, size, gap and radius is a named variable in `shared/tokens.css`, and every
stylesheet uses the names, never raw values:

```css
--color-accent: oklch(34% 0.062 196);   /* the deep teal of the primary action */
button.primary { background: var(--color-accent); color: var(--color-accent-ink); }
```

Why it matters: one change in the token file restyles every screen, and the colours stay in
agreement. Colours are written in **OKLCH** (lightness, chroma, hue), so "the same teal, a bit
darker" is one number changed, and contrast is easy to reason about.

## The design (your decisions)

| Decision | Why |
|---|---|
| **Full redesign, not a reskin** | The judges see the screens first; layout and hierarchy needed to change, not only colours |
| **Look from your reference** | Near-white paper with a mint tint, deep-teal ink and buttons, mint wells, one peach for "safe and waiting" |
| **Satoshi** | A geometric sans close to the reference, but not the font every generated site uses. Hindi, Marathi, Tamil and Telugu fall back to Noto Sans, so every language renders well |
| **Colour only for actions and status** | Teal for the one primary action, mint for live and settled, peach for paused and safe, red only for holds and danger |

## How it works

- `shared/tokens.css`: the palette, type scale, spacing, radii, motion timings.
- `shared/base.css`: shared rules every page uses: buttons (pill, eight states), fields, badges,
  cards and wells, the top bar and tabs, focus rings, reduced motion. Its first lines are the design
  stamp (the decisions, in one place).
- `customer/customer.css`, `staff/staff.css`, `demo/demo.css`, `landing.css`: each screen's layout.
- The HTML kept every `id`, field, link and handler, so `customer.js`, `staff.js` and the tests
  run unchanged. Only display strings changed: the "–" placeholders now say "waiting".

Two surfaces, used on purpose: a **card** (hairline border) for things you act on, a **well** (mint
fill, no border) for things you read. Never a card inside a card.

## How to see it

1. Open `/`: three doors.
2. Customer app on a laptop: the phone frame; on a phone: full screen.
3. Staff console: sign in, open a case; demo panel: "Customer at the counter" then open that case to
   see the counter check panel.

## Checks

- Browser (Playwright): landing, customer register, home and paused screens, staff sign-in, case and
  counter panel, demo panel, at 1280 x 800 and 375 x 812. No console errors.
- Design lint (Hallmark `sloplint`, rendered pages): no open findings; every link, field and heading
  from before is still there (9/9 links, 25/25 fields, 31/31 headings).
- Tests: 323 passed.
