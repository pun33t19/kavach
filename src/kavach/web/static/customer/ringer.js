// The ring of an incoming bank call while the app is open: a soft two-note chime and, on Android,
// the phone's vibration (iPhone browsers cannot vibrate). Browsers allow sound and vibration only
// after the person has tapped the page once, so the sound is unlocked on the first tap; before that
// the call still shows, silently. When the app is closed, the push notification rings instead.

const VIBRATION = [700, 300, 700]; // buzz, pause, buzz
const RING_EVERY_MS = 3000;
const GIVE_UP_MS = 45000; // a real phone stops ringing too
const VOLUME = 0.12;
const NOTES = [ // seconds after the ring starts, frequency in Hz: two rising pairs (G5, C6)
  [0, 784], [0.18, 1047], [0.62, 784], [0.8, 1047],
];

let ctx = null;
let timer = 0;
let stopAt = 0;

function unlock() {
  try {
    ctx ??= new AudioContext();
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
  } catch {
    ctx = null; // no Web Audio: vibration only
  }
}
window.addEventListener("pointerdown", unlock, { capture: true, passive: true });
window.addEventListener("keydown", unlock, { capture: true });

function note(at, frequency) {
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "sine";
  osc.frequency.value = frequency;
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(VOLUME, at + 0.02); // quick attack, then a bell-like decay
  gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.5);
  osc.connect(gain).connect(ctx.destination);
  osc.start(at);
  osc.stop(at + 0.55);
}

function ringOnce() {
  if (document.hidden) return;
  if (ctx?.state === "running") {
    const start = ctx.currentTime + 0.03;
    for (const [offset, frequency] of NOTES) note(start + offset, frequency);
  }
  try {
    // Only after a tap on the page: before that, browsers refuse and log a warning.
    if (navigator.userActivation?.hasBeenActive) navigator.vibrate?.(VIBRATION);
  } catch {
    /* vibration blocked: the sound and the animation still ring */
  }
}

export function startRinging() {
  stopAt = Date.now() + GIVE_UP_MS;
  if (timer) return;
  ringOnce();
  timer = setInterval(() => (Date.now() > stopAt ? stopRinging() : ringOnce()), RING_EVERY_MS);
}

export function stopRinging() {
  clearInterval(timer);
  timer = 0;
  try {
    if (navigator.userActivation?.hasBeenActive) navigator.vibrate?.(0);
  } catch {
    /* nothing to stop */
  }
}
