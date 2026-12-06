# 16 · Insights and the morning digest

Ticket: #12 follow-up · Phase 5

## What we built

- **An Insights page** for staff at `/staff/insights/`, with an "Insights" tab in the staff
  console and the demo panel. One control groups everything by **weeks, months or years**. The
  page shows:
  - six KPI tiles: money protected (the large teal tile), scams stopped, transfers flagged, genuine
    customers cleared, the share of genuine customers who were held, and the median time to a
    decision. Each tile has a change against a fair comparison and a sparkline;
  - outcomes over time (stacked columns) and money protected over time (an area chart);
  - two donuts: how cases ended, and where flagged transfers started (mobile app, UPI, branch);
  - hotspots: a day-by-hour heatmap, a tile map of India (one square per state), and the busiest
    branches or cities;
  - who the scammers posed as (CBI, police, TRAI…), flagged customers by age band, and how
    customers answered (voice call, tapped answers, counter check).
- **A morning digest** card at the top of the page: yesterday's numbers, compared with the day
  before and with the usual for that weekday, plus three or four sentences written by the
  back-office agent. Staff can press **Generate now**; Cloud Scheduler makes one at 9:00 India
  time every day.
- **Two years of synthetic history** (`src/kavach/bank/history.py`): about 6,700 invented closed
  cases across 26 made-up "Demo Bank" branches in real cities. Without it, a demo database has only
  the few cases made during the demo, and charts by month or year would be empty.
- **Files:**
  - `bank/history.py`: the invented history;
  - `bank/insights.py`: every count;
  - `bank/digest.py`: the digest and the agent's prompt;
  - `bank/insights_api.py`: the routes;
  - `web/static/staff/insights/`: the page;
  - `scripts/schedule-digest.sh`: the Cloud Scheduler job.

## Your decisions

| Question | You chose |
|---|---|
| Where the history comes from | Seed synthetic history |
| Where the digest goes | A card in the console |
| Who writes the digest | The agent writes, code counts |
| Which hotspots | Day × hour heatmap, branch and city ranking, India map by state |

For the map, we used a **tile map**: one square per state, placed roughly where the state lies. A
real map outline needs a map file downloaded from the internet, which needs your permission. The
tile map needs no file, and every state is the same size, so a small state with many cases is
still easy to see.

## How it works

**1. The history is apart from everything else.** It lives in its own table, `history_cases`.
The case queue, the risk rules, repeat-attempt lookups and the back-office agent all read the
`cases` table, so they never see it (`test_history_never_reaches_the_queue_or_the_agent`). The
rows have a branch, a city and a state, but no names, numbers or accounts (invariant 6). Each day
has its own seeded random generator (`random.Random(day.toordinal())`). So a day's cases are the
same whenever the table is rebuilt, for example after a demo reset. The page says "synthetic
history" at the top.

**2. One function counts; the page only draws.** `insights.insights(conn, period)` joins history
and live cases into one list of rows, then builds every number the page shows. The tests check
that every chart adds up to the same total.

**3. Comparisons: this period so far against all of the last one (your choice).** On a
Wednesday, "this week" means Monday and Tuesday, because today is still running. These are compared
with the whole of last week, Monday to Sunday:

- **Counts and money** show as a share of last week's total, for example "56% of last week's total
  (59)". They have no red or green: two days against seven is neither good nor bad.
- **Rates and medians** compare directly, coloured by whether the change is good. These are the
  share of genuine customers held and the time to a decision.

On the first day of a week, month or year nothing is complete yet. So the page compares last week
with the whole week before it.

**4. The model proposes, code decides, again.** `insights.day_numbers` counts yesterday. Code then
formats those numbers into plain lines (`digest.facts`), for example "Money protected: ₹24,30,500
(day before: ₹29,58,000; usual: ₹31,77,875)". The back-office agent gets only those lines, with
the instruction to use them exactly and call no tool. It returns sentences, and the card shows
code's numbers beside them. If the agent is down, the digest keeps the numbers and says the
summary is missing.

**5. How the app knows the caller is really Cloud Scheduler.** The job route
`POST /api/jobs/morning-digest` is public on the internet, so it must check who calls:

1. Cloud Scheduler signs in as its own service account, `kavach-scheduler`, which has no roles.
2. With every call it sends a Google-signed **OIDC identity token** whose audience is
   `kavach-morning-digest`.
3. The app checks the token with `google.oauth2.id_token.verify_oauth2_token`. This checks
   Google's signature, the expiry and the audience.
4. The app then checks that the token's `email` is the configured service account and that
   `email_verified` is true.

Anyone else gets 401 or 403. With no account configured, the route returns 404.

**6. Charts by a method, not by eye.** The page follows the dataviz skill's procedure:

- **Form first.** Columns for counts over time, an area for money over time, donuts for parts of a
  whole (at most five parts, with values beside them), a heatmap for day × hour, and ranked bars.
- **Colour last, and checked by a script.** The palette validator checks colour-blind separation,
  normal-vision separation, lightness, chroma and contrast. Our first palette failed: the brand
  teal was too grey, and blue sat too close to violet. The fixed palette is in `tokens.css` as
  `--chart-*`. Entry points use a second set of hues, so no colour means two things on one page.
  Counts use a single-hue teal ramp, from light to dark.
- **Every chart has a table view**, and every value in a tooltip is also in that table.
  Keyboard users can Tab through columns, donut slices and states. On the heatmap they use the
  arrow keys.
- **Motion:** columns grow from the baseline, the money line draws itself, the donuts sweep round,
  heatmap cells fade in by hour, and KPI numbers count up. All of it uses transform, opacity, a
  clip-path or a stroke offset. With "reduce motion" set, everything appears at once.
- **Refetch keeps the frame:** switching weeks, months or years dims the old charts until the new
  numbers arrive.

## Design choices made for you

| Choice | Why | Alternative |
|---|---|---|
| A setting, `KAVACH_SYNTHETIC_HISTORY` (on by default), which tests turn off | Seeding takes about 0.1 s per fresh database. With it on, the test suite went from 26 s to 44 s | Always seed |
| Live demo cases count at the demo staff's branch (Andheri West, Mumbai) | Demo customers have no branch of their own | Leave live cases off the map |
| The digest stores the maker's name ("Arjun Mehta" or "Cloud Scheduler"); the audit log keeps the id | The card is for people; the audit log is the record | Store the id and look the name up |
| Scheduler at 9:00, the job in asia-south1 | The fraud team's morning, India time | 18:00, as the old Gemini Enterprise plan had it |

## How to verify

1. `uv run pytest tests/test_insights.py`: 21 tests, covering:
   - history determinism and isolation;
   - totals;
   - comparisons against all of the last period;
   - the digest with and without the agent;
   - every refusal on the job route.
2. Locally: `uv run kavach`, sign in on `/staff/`, open the Insights tab, then:
   - switch between weeks, months and years;
   - hover a column, a slice and a state;
   - press Tab onto the heatmap and use the arrow keys;
   - press "Show table";
   - press Generate now (it needs `KAVACH_BACK_OFFICE_AGENT` for the summary).
3. On Google Cloud:
   1. Run `scripts/schedule-digest.sh` once.
   2. Then run `gcloud scheduler jobs run kavach-morning-digest --location asia-south1`.
   3. Reload Insights: the card says "Made by Cloud Scheduler".

## Concepts to quiz later

- Why compare complete days, not "this week so far" against all of last week?
- What does an OIDC token's audience protect against, and why also check the email?
- Why does the agent get formatted facts, not the database or a tool?
- Why must a colour mean one thing on a page, and why validate a palette with a script?
