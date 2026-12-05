# 13 · UI design pass: one calm teal system

Ticket: #13 · Phase 5

## What we built

A new look for every screen, with the same behaviour underneath:

- **Landing page (`/`)**: the name, one sentence, and three doors: the customer bank app, the staff
  console and the demo panel. Below them, one check in three real screens: the paused transfer, the
  live call, and the staff case card with its cited signals.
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

## Concept: motion with a job

Every animation answers "what does this tell the user?". If nothing, it does not move.

| Where | What moves | Why |
|---|---|---|
| Customer app, screen change | the new screen rises 8px and fades in (320 ms) | shows that the screen changed, without a jump |
| Paused screen | the banner, amount, question and buttons arrive 40 ms apart | the eye reads them in order: what happened, how much, what we ask |
| Incoming bank call | a heads-up banner drops in from the top with a small overshoot; the icon rocks; tapping it grows into the full call screen, whose parts arrive top to bottom while two rings pulse from the bank's shield | a phone that rings looks like a phone that rings (see the next section) |
| Outcome and safe banners | a small pop (scale 0.96 to 1) | a result is a moment, not another line of text |
| Staff queue | only a case that is new since the last poll slides in and flashes mint | the poll redraws the list every few seconds; animating every row would flicker |
| Opening a case | the case card fades in (180 ms) | the content swapped; nothing moved |
| Buttons | press shrinks to 97% | the tap was heard |
| Landing | the name and doors rise in once; the screenshots rise in as you scroll to them | first impression only |

Rules we kept: only `transform` and `opacity` move (no layout work for the browser), one easing curve
(`--ease-out`), nothing over half a second, hover effects only on devices with a mouse, and with
**reduced motion** turned on in the phone's settings everything fades instead of moving.

The trick for polled lists: `staff.js` and the demo panel keep a `Set` of the cases (or messages)
already shown. On each poll, only items not in the set get the `is-new` class, and the first render
marks everything as seen, so a page load does not animate the whole list.

## Concept: the voice visual

On the live call screen (and the teller's counter check) a teal circle swells while Kavach speaks and
five bars rise while the customer speaks, like most voice-assistant apps.

How it gets the loudness, in `customer/voice.js`:

```js
const outLevel = ctx.createAnalyser();  // Web Audio node that only listens
output.connect(outLevel);               // Kavach's voice already flows through `output`
...
levels() {                              // called by the visual on every frame
  outLevel.getFloatTimeDomainData(outSamples);
  // root mean square of the last 1024 samples = how loud Kavach is right now
}
```

The customer's loudness is the RMS the microphone code already computes for silence detection, read
**after the echo gate**, so Kavach's own voice leaking back from the loudspeaker never lifts the bars.

`customer/voice-visual.js` reads both levels with `requestAnimationFrame` (once per screen refresh)
and sets `transform: scale(...)` directly. Two details make it feel alive rather than twitchy:
**fast attack, slow release** (the circle jumps with a syllable and settles between words), and a
square-root curve so quiet speech still shows. It also sets `data-state` to `speaking`, `listening`,
`connecting` or `ended`, which CSS uses for the bars' brightness and the slow "breathing" while the
call connects. It is decorative (`aria-hidden`); the status line says the same thing in words.

## The incoming call, like a phone's own

A judge is likely to ask "why is this a call inside an app, not a real phone call?". The answer is on a deck slide
(`docs/deck/slides.md`): a scammer can fake caller ID, not the bank's signed-in app. The screen had
to look as trustworthy as that argument, so it now behaves like a phone's own incoming call.

- **Heads-up banner** (`#call-banner` in `customer/index.html`). A dark card that drops over
  whatever screen is open, with "Verified call in your bank app", the amount it is about, and
  **Decline** and **Answer** right on it. It sits in a zero-height `position: sticky` anchor, so it
  stays at the top of the phone frame however far the page is scrolled, without taking space.
- **Ring and vibration** (`customer/ringer.js`). A soft two-note chime made with Web Audio (no sound
  file) and `navigator.vibrate([700, 300, 700])`, every 3 seconds, stopping after 45 seconds like a
  real phone. Browsers allow both only after the person has tapped the page once, so the audio is
  unlocked on the first tap and vibration waits for `navigator.userActivation.hasBeenActive`
  (calling it earlier only logs a warning). iPhone browsers cannot vibrate at all.
- **Banner to full screen** (`openCall()` in `customer.js`). Tapping the banner runs
  `document.startViewTransition()`. The banner and the full call screen share
  `view-transition-name: call-card` (and their icons share `call-icon`), so the browser animates
  one into the other: the card grows to fill the phone and the icon flies to its new place. The
  call screen's corners follow the phone frame's inside edge (`border-radius: 38px`), because the
  transition is drawn above the frame and would otherwise show square corners. Browsers without
  view transitions, and reduced motion, get the screen's own fade-in instead.
- **Live controls.** A call timer, and **Mute**, **Hang up** and **Louder**. Mute sends silence to
  the gateway (`setMuted` in `voice.js`), so the model hears nothing; Louder raises a gain node on
  Kavach's voice (a web page cannot switch between earpiece and speaker). Both are toggle buttons
  with `aria-pressed`; their labels stay the same when on, as on a phone, because "Unmute, pressed"
  reads as a double negative to a screen reader.
- **Copy.** "Your bank will call you in this app, from 1600-XXX-XXXX": the customer learns where
  the real call will come from before it comes.

## Two bugs the live test found

- **Lost first words.** `voice.js` opened the WebSocket, then awaited loading the microphone module,
  then attached `ws.onmessage`. Messages that arrived during the await ("started", Kavach's first
  words) were dropped, so the screen stayed on "Connecting". Fix: load the module first, then open
  the socket and attach its handlers with no `await` in between.
- **Glued words.** The Live API sends transcript pieces like `"Namaste, main"` and `"Kavach hoon"`;
  joining them as-is gave "mainKavach". `join_chunks()` in `voice/gateway.py` (and `joinChunks` in
  `customer.js`) adds a space when neither side has one and the next piece doesn't start with
  punctuation (including the Devanagari full stop "।"). Test:
  `test_transcript_chunks_keep_the_space_between_words`.

## Smaller fixes

- App icons and the favicon are the teal shield (they were still navy).
- Display strings no longer join facts with a middle dot ("Meera Iyer · Teller · …"): commas and
  plain sentences read better aloud to a screen reader, and the action log puts the time on its own
  muted line. Citation dates read "6 Oct 2024" and never break at a hyphen.

## How to see it

1. Open `/`: three doors, then scroll to the three screenshots.
2. Customer app on a laptop: the phone frame; on a phone: full screen.
3. Staff console: sign in, open a case; demo panel: "Customer at the counter" then open that case to
   see the counter check panel.
4. Incoming call: close an FD in the customer app (tap the page once first so it may ring). The
   banner drops in and rings; tap it to grow it into the full call screen, or answer or decline
   from the banner itself. Best on a real phone: Android also vibrates.
5. Live call: answer, and watch the circle swell while Kavach speaks and the bars rise when you
   answer. Try Mute (the bars stay flat) and Louder. Turn on "Reduce motion" in your system
   settings: nothing moves, things fade, and the circle only brightens.

## Checks

- Browser (Playwright): landing, customer register, home and paused screens, staff sign-in, case and
  counter panel, demo panel, at 1280 x 800 and 375 x 812. No console errors.
- Design lint (Hallmark `sloplint`, rendered pages): no open findings; every link, field and heading
  from before is still there (9/9 links, 25/25 fields, 31/31 headings).
- Live call in headless Chrome with a recorded customer clip as the microphone
  (`--use-file-for-fake-audio-capture`): the visual goes idle, then speaking, the transcript fills
  with spaced words, no console errors. The same run took the landing screenshots.
- Incoming call in headless Chrome at 1280 x 900 and 375 x 812, with `navigator.vibrate` and the
  audio oscillators counted: the banner appears with the amount, rings (1 vibration, 4 chime notes),
  grows into the call screen (dark status bar, banner gone), answers into a live call (timer
  running, Mute and Louder pressed, ringing stopped), and answer and decline from the banner both
  work; with reduced motion nothing rocks. No console errors or warnings.
- Tests: 324 passed.
