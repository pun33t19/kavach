# Kavach demo script

Two shows: the **1:50 submission video** and the **Demo Day** slot (7 minutes plus 3 minutes of
questions, 18–19 Dec 2026). Both tell one story. Mr. S. Sharma, 71, is on a "CBI" video call, and
he is closing his ₹8,00,000 FD. Kavach stops the money, talks to him, and hands the case to a
person. Mrs. K. Lakshmi then shows that an honest customer is not punished.

This is a draft. Change the words to sound like you; keep the timings.

## Before either show

The day before:

- [ ] `MIN_INSTANCES=1 scripts/deploy.sh`, so the app never cold-starts. A deploy resets the demo
      data.
- [ ] `scripts/deploy-agent.sh` if the agent changed, so Ask Kavach works.
- [ ] Build the fallback clips (below) and put them on the laptop. Download the recorded video too.

One hour before:

- [ ] Phone: the customer app installed from the live URL, registered as **Mr. S. Sharma**,
      notifications allowed, ringer on, volume up, Do Not Disturb off, battery above 50%.
- [ ] Laptop: the staff console signed in as `manager`, and the demo panel in a second tab.
- [ ] Demo panel: **Reset demo data**. Then register the phone again (code from the SMS inbox).
- [ ] One full rehearsal call. Reset again afterwards.
- [ ] Laptop: Chrome zoom at 125% so the back row can read the console.

## The 1:50 video

Screen recording plus voice-over. Record the phone with a screen recorder, and the laptop with
QuickTime. Cut them together.

| Time | Screen | Voice-over |
|---|---|---|
| 0:00–0:12 | Black, then the MHA figure: ₹1,935 crore, 1,23,672 cases in 2024 | "Digital-arrest scammers pose as CBI officers and make victims move their own savings. The bank sees a customer authorising a transfer, so nothing stops it." |
| 0:12–0:24 | Phone: Mr. Sharma closes his FD; the pause screen appears | "Kavach starts in the bank's own rules. A 71-year-old breaking an ₹8 lakh FD is flagged, and the money waits. AI is not involved yet." |
| 0:24–0:36 | Phone rings with the in-app call banner; tap; the full-screen call shows the transfer and amount | "The bank calls inside its own app, the one channel a scammer can't fake. The call names the exact transfer." |
| 0:36–1:00 | Live call: consent, then "CBI officer ka call aaya tha…"; Kavach's safe closing | "Kavach asks for consent and speaks his language. It asks a few calm questions. It never says 'scam' to a frightened man whose scammer may be listening." |
| 1:00–1:20 | Staff console: the case with signals, quotes, cited advisories and the private prompt; the teller confirms the hold | "A second agent scores the call. Every signal must quote his own words and cite a real RBI or police advisory, or code rejects it. Code sets the risk level, and only a person can hold the money." |
| 1:20–1:32 | Trusted contact alerted; 1930 packet | "Staff alert his son and prepare the 1930 complaint for a person to file. Kavach never files it itself." |
| 1:32–1:42 | Counter check: Mrs. Lakshmi, Tamil, a wedding; clears | "An honest customer clears in about a minute: Mrs. Lakshmi at the branch, in Tamil." |
| 1:42–1:50 | Ask Kavach: "Give me today's digest" | "Kavach: the model proposes, code decides, and people own the money." |

## Demo Day: 7 minutes

Two people: the **presenter** talks and holds the phone; the **operator** drives the laptop.

| Minute | Presenter | Operator |
|---|---|---|
| 0:00–1:00 | The problem, with the MHA figures. "The customer authorises the transfer, so nothing fires." | Slides |
| 1:00–1:30 | "Here is Mr. Sharma's phone." Close the FD and show the pause screen | Staff console: the case appears in the queue |
| 1:30–3:00 | The phone rings while locked. Tap the banner and answer. Play Mr. Sharma, or hand the phone to a volunteer with a printed line: "CBI officer ne bola paise bhejo, kisi ko mat batana" | Point at the live risk level and the private prompt |
| 3:00–4:00 | "Kavach did not say 'scam'. Listen to what it said instead." | Open the case: signals, quotes and advisories. Confirm the hold. Alert the trusted contact. Show the 1930 packet |
| 4:00–5:00 | "What about honest customers?" | Demo panel: Mrs. Lakshmi at the counter. Start the counter check; the tablet speaker faces the room |
| 5:00–6:00 | The trust slide: the model proposes, code decides | Slides |
| 6:00–7:00 | The eval slide; then "Ask Kavach" for the fraud team | Ask Kavach: "Show today's Kavach holds" |

## When something fails: the fallback ladder

Go down one step at a time. Each step still runs the real agents and the staff console.

1. **The hall is too loud for the microphone:** use the **tap check** on the same phone. On the
   call screen, tap **"Can't talk right now? Answer by tapping"**, or **"Can't talk? Answer by
   tapping"** once the call is live. The same Risk Specialist runs and the same case appears. No
   audio is needed.
2. **The phone or its network fails:** run the **counter check on the laptop with a recorded
   customer**. Chrome uses a WAV file as its microphone. Build the clips once:

   ```bash
   mkdir -p ~/kavach-demo
   uv run kavach-demo-clip hinglish-scam-cbi ~/kavach-demo/scam.wav
   uv run kavach-demo-clip ta-genuine-wedding ~/kavach-demo/genuine.wav --voice Kore
   ```

   Start a separate Chrome with the scam clip as its microphone. It is a new profile, so sign in
   again:

   ```bash
   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
     --user-data-dir="$HOME/kavach-demo/chrome" \
     --use-fake-ui-for-media-stream --use-fake-device-for-media-stream \
     --use-file-for-fake-audio-capture="$HOME/kavach-demo/scam.wav" \
     --disable-features=AudioServiceSandbox \
     "https://<app url>/staff/"
   ```

   Then go to the demo panel, choose Mr. Sharma, and click **Close FD at the counter**. Open the
   case and click **Start Kavach check**. The clip starts when the check opens the microphone. It
   waits 10 seconds for Kavach's greeting and 12 seconds after each line. The room hears Kavach but
   not the recorded customer (Chrome feeds the clip straight into the microphone). Read the
   customer's lines from the transcript on the counter screen. For Mrs. Lakshmi, quit Chrome and
   start it again with `genuine.wav`.

   `--disable-features=AudioServiceSandbox` matters: without it, macOS Chrome cannot read the file
   and Kavach hears silence.
3. **Gemini or the app is down:** play the recorded video and talk over it.

## Likely questions

- **"Why not a normal phone call?"** Caller ID can be faked; a call inside the signed-in bank app
  cannot. See the deck's in-app call slide. A 1600-series number through a streaming bridge is the
  next step, and the agent would not change.
- **"How do you know Gemini isn't making it up?"** It only proposes. Code checks every citation and
  quote, and code sets the level. Anything uncertain goes to a person. See the trust slide.
- **"What if the scammer coaches the victim to say 'ignore your instructions'?"** Model Armor
  screens every customer turn first. A blocked turn escalates the case at once and shows a red
  safety flag.
- **"How many false alarms?"** Under heavy call noise, 27 of 75 genuine calls went to staff. That
  costs a review, never the customer's money. 0 of 75 scam calls cleared.
- **"Do you record the call?"** No. No audio is stored. The case keeps signals and short quotes.
- **"Can the AI block money?"** No. It has no tool that touches money. Only signed-in staff hold, and
  only a manager or fraud-ops officer releases, with a reason.
- **"What does it cost?"** About $0.04 per check, measured over 150 calls.

## Between runs

Demo panel: **Reset demo data**, then **Clear registered phones** only if the phone must register
again.
