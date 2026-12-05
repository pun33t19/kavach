// The voice visual for a live call: Kavach's voice swells the orb, the customer's voice lifts the
// bars. Shared by the customer's phone and the teller's tablet. Decorative only (aria-hidden): the
// status line beside it says the same thing in words.

const BAR_SHAPE = [0.55, 0.8, 1, 0.8, 0.55]; // the middle bar moves most
const QUIET = 0.06; // below this a level counts as silence
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function span(className) {
  const el = document.createElement("span");
  el.className = className;
  return el;
}

// Speech RMS sits around 0.02 to 0.3: map it to 0..1 with a curve that keeps quiet speech visible.
function loudness(rms) {
  return Math.min(1, Math.sqrt(Math.max(0, rms) * 6));
}

export function createVoiceVisual(root) {
  const stage = span("vv-stage");
  const halo = span("vv-ring");
  const ring = span("vv-ring vv-ring-outer");
  const orb = span("vv-orb");
  stage.append(halo, ring, orb);
  const bars = span("vv-bars");
  const barEls = BAR_SHAPE.map(() => span("vv-bar"));
  bars.append(...barEls);
  root.replaceChildren(stage, bars);
  root.dataset.state = "idle";

  let call = null;
  let frame = 0;
  let kavach = 0;
  let customer = 0;

  function draw(time) {
    const levels = call?.levels?.() || { kavach: 0, customer: 0 };
    const k = loudness(levels.kavach);
    const c = loudness(levels.customer);
    // Fast attack, slow release: the orb jumps with a syllable and settles between words.
    kavach += (k - kavach) * (k > kavach ? 0.35 : 0.08);
    customer += (c - customer) * (c > customer ? 0.4 : 0.12);
    root.dataset.state = kavach > QUIET ? "speaking" : customer > QUIET ? "listening" : "idle";

    if (reduceMotion.matches) {
      // No movement: the halo and bars only brighten with the voice.
      halo.style.opacity = String(0.15 + kavach * 0.6);
      bars.style.opacity = String(0.35 + customer * 0.65);
    } else {
      orb.style.transform = `scale(${1 + kavach * 0.14})`;
      halo.style.transform = `scale(${1 + kavach * 0.42})`;
      halo.style.opacity = String(0.18 + kavach * 0.5);
      ring.style.transform = `scale(${1 + kavach * 0.75})`;
      ring.style.opacity = String(kavach * 0.45);
      barEls.forEach((bar, i) => {
        const wobble = 0.75 + 0.25 * Math.sin(time / 110 + i * 1.3);
        bar.style.transform = `scaleY(${0.14 + customer * BAR_SHAPE[i] * wobble * 0.86})`;
      });
    }
    frame = requestAnimationFrame(draw);
  }

  function reset() {
    for (const el of [orb, halo, ring, bars, ...barEls]) {
      el.style.transform = "";
      el.style.opacity = "";
    }
    kavach = 0;
    customer = 0;
  }

  return {
    connecting() {
      cancelAnimationFrame(frame);
      call = null;
      reset();
      root.dataset.state = "connecting";
    },
    attach(handle) {
      call = handle;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(draw);
    },
    stop() {
      cancelAnimationFrame(frame);
      frame = 0;
      call = null;
      reset();
      root.dataset.state = "ended";
    },
  };
}
