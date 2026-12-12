// Customer bank app (Demo Bank). The phone first registers as a customer with a one-time SMS
// code (simulated device binding); then it can allow alerts so the bank's call arrives as a push.
import { PAUSE_COPY, rupees } from "/shared/i18n.js";
import { createAudio, MicUnavailable, startVoiceCall } from "/customer/voice.js";
import { createVoiceVisual } from "/customer/voice-visual.js";
import { startRinging, stopRinging } from "/customer/ringer.js";

const $ = (id) => document.getElementById(id);
const SCREENS = ["register", "home", "send", "upi", "statement", "paused", "waiting", "done", "call",
  "call-declined", "live", "tap", "outcome"];
const TABS = ["home", "send", "upi", "statement"]; // the tab bar's sections
let customer = null;
let currentTransfer = null;
let currentCallId = null;
let pushKey = null;
let registerCustomerId = null; // the customer being registered (a demo customer or a participant)
let callbackNumber = "";
const seenCalls = new Set();

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function show(name, { fromTab = false } = {}) {
  $("loading").classList.add("hidden");
  for (const s of SCREENS) $(`screen-${s}`).classList.toggle("hidden", s !== name);
  // The tab bar shows only on the four sections; the safety check and the call take the screen.
  $("tabbar").classList.toggle("hidden", !TABS.includes(name));
  const tabs = [...$("tabbar").querySelectorAll("button")];
  const before = fromTab && !reduceMotion.matches ? tabs.map((t) => t.getBoundingClientRect().left) : null;
  for (const tab of tabs) {
    if (tab.dataset.tab === name) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  // The pill moved: the round buttons slide to their new places instead of jumping (FLIP: measure,
  // change, then animate each from where it was, with transform only).
  if (before) {
    tabs.forEach((tab, i) => {
      const dx = before[i] - tab.getBoundingClientRect().left;
      if (Math.abs(dx) > 0.5) {
        tab.animate([{ transform: `translateX(${dx}px)` }, { transform: "none" }],
          { duration: 260, easing: "cubic-bezier(0.16, 1, 0.3, 1)" });
      }
    });
  }
  // Switching tabs is instant, like a phone app's tab bar; other screen changes rise in.
  document.querySelector(".phone").classList.toggle("tab-switch", fromTab);
  if (name === "statement") loadStatement();
  window.scrollTo(0, 0);
  document.querySelector(".phone").scrollTop = 0; // the desktop phone frame scrolls inside itself
  // The phone's status bar turns dark with the full-screen call, like a real incoming call.
  const theme = document.querySelector('meta[name="theme-color"]');
  theme.dataset.light ??= theme.content;
  theme.content = name === "call"
    ? getComputedStyle(document.documentElement).getPropertyValue("--color-ink").trim() || theme.dataset.light
    : theme.dataset.light;
}

const FIELD_NAMES = {
  phone: "Your mobile number", contact_phone: "The trusted contact's number", name: "Your name",
  contact_name: "The trusted contact's name", age: "Age", code: "The code",
  email: "Your email", contact_email: "The trusted contact's email",
};

function fieldProblem(error) {
  // Turns the server's validation error into a sentence that names the field.
  const field = (error?.loc || []).slice(-1)[0];
  const label = FIELD_NAMES[field];
  if (!label) return "Please check what you entered.";
  if (field.includes("phone")) return `${label} should look like +91 98765 43210.`;
  if (field.includes("email")) return `${label} should look like name@example.com, or leave it empty.`;
  return `${label}: ${error.msg}`;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? fieldProblem(body.detail[0]) : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

function fillCallbackNumbers() {
  for (const el of document.querySelectorAll(".callback-number")) el.textContent = callbackNumber;
}

// --- Registration (simulated device binding) -------------------------------------------------

async function showRegister() {
  const customers = await api("/api/customers");
  const select = $("register-customer");
  select.replaceChildren();
  for (const c of customers) {
    const option = document.createElement("option");
    option.value = c.id;
    option.textContent = `${c.name} (${c.age}, ${c.language})`;
    select.append(option);
  }
  const preset = new URLSearchParams(location.search).get("customer");
  if (preset) select.value = preset;
  registerCustomerId = null;
  $("register-step-customer").classList.remove("hidden");
  $("register-step-join").classList.add("hidden");
  $("register-step-code").classList.add("hidden");
  $("register-error").textContent = "";
  show("register");
}

async function sendCode() {
  $("register-error").textContent = "";
  registerCustomerId = registerCustomerId || $("register-customer").value;
  try {
    const result = await api("/api/devices/start", {
      method: "POST",
      body: JSON.stringify({ customer_id: registerCustomerId }),
    });
    showCodeStep(result);
  } catch (error) {
    $("register-error").textContent = error.message;
  }
}

const SENT_VIA = { meta: "WhatsApp", twilio: "WhatsApp", twilio_sms: "SMS", email: "email" };

// `sent` lists the live channels the code really went to (masked); the demo SMS inbox always has it.
function showCodeStep(result) {
  const live = (result.sent || []).map((s) => `by ${SENT_VIA[s.via] || s.via} to ${s.to}`);
  $("register-sent").textContent = live.length
    ? `Code sent ${live.join(" and ")} (also in the demo SMS inbox).`
    : `Code sent by SMS to ${result.to}.`;
  $("register-code").value = "";
  $("register-step-customer").classList.add("hidden");
  $("register-step-join").classList.add("hidden");
  $("register-step-code").classList.remove("hidden");
  $("register-code").focus();
}

async function openJoin() {
  $("register-error").textContent = "";
  $("register-step-customer").classList.add("hidden");
  $("register-step-join").classList.remove("hidden");
  try {
    const info = await api("/api/participants/info");
    $("join-hours").textContent = info.hours;
    const number = (info.whatsapp_number || "").replaceAll(" ", "\u00a0"); // keep it on one line
    const whatsapp = {
      meta: `For WhatsApp, first send "${info.join_phrase}" to ${number} from your phone and your trusted contact's phone (again if 24 hours pass); both numbers must be on the demo's test list.`,
      twilio: `For WhatsApp, first send "${info.join_phrase}" to ${number} from the phone that should receive messages (on a Twilio trial, one verified phone at a time).`,
    };
    const lines = [];
    if (info.channels.length) lines.push(`Your code and the bank's alerts are sent by ${channelList(info.channels)}.`);
    if (info.channels.includes("sms")) lines.push("SMS reaches only numbers verified in the demo's Twilio trial.");
    if (info.join_phrase && whatsapp[info.whatsapp_provider]) lines.push(whatsapp[info.whatsapp_provider]);
    lines.push(info.channels.length
      ? "Your code is always in the demo SMS inbox too."
      : "No live messaging on this server: your code will appear in the demo panel's SMS inbox.");
    $("join-sandbox").textContent = lines.join(" ");
  } catch {
    $("join-sandbox").textContent = "";
  }
}

const CHANNEL_NAMES = { whatsapp: "WhatsApp", sms: "SMS", email: "email (if you add one)" };

function channelList(channels) {
  const names = channels.map((c) => CHANNEL_NAMES[c] || c);
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
}

async function joinDemo(event) {
  event.preventDefault();
  $("register-error").textContent = "";
  if (!$("join-consent").checked) {
    $("register-error").textContent = "Please tick the consent box to join.";
    return;
  }
  try {
    const result = await api("/api/participants", {
      method: "POST",
      body: JSON.stringify({
        name: $("join-name").value,
        phone: $("join-phone").value.replace(/[\s-]/g, ""),
        language: $("join-language").value,
        age: Number($("join-age").value),
        contact_name: $("join-contact-name").value,
        contact_phone: $("join-contact-phone").value.replace(/[\s-]/g, ""),
        email: $("join-email").value.trim() || null,
        contact_email: $("join-contact-email").value.trim() || null,
        relation_to_contact: $("join-relation").value || null,
        consent: true,
      }),
    });
    registerCustomerId = result.customer_id;
    showCodeStep(result);
  } catch (error) {
    $("register-error").textContent = error.message;
  }
}

async function verifyCode() {
  $("register-error").textContent = "";
  const code = $("register-code").value.trim();
  if (!/^\d{6}$/.test(code)) {
    $("register-error").textContent = "Enter the 6-digit code you were sent.";
    return;
  }
  try {
    const result = await api("/api/devices/verify", {
      method: "POST",
      body: JSON.stringify({ customer_id: registerCustomerId, code }),
    });
    await enterApp(result.customer.id, result.device);
  } catch (error) {
    $("register-error").textContent = error.message;
  }
}

async function switchCustomer() {
  await api("/api/devices/me", { method: "DELETE" }).catch(() => {});
  customer = null;
  showRegister();
}

// --- Alerts (Web Push) -------------------------------------------------------------------------

const isIos = () => /iPhone|iPad|iPod/.test(navigator.userAgent);
const isInstalled = () =>
  window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const pushSupported = () =>
  "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

function renderAlerts(device) {
  const text = $("alerts-text");
  const allow = $("alerts-allow");
  allow.classList.add("hidden");
  if (!pushKey) {
    text.textContent = "Alerts are not set up on this server. Keep the app open during a check.";
  } else if (isIos() && !isInstalled()) {
    text.textContent =
      "To get alerts on iPhone: tap Share, then Add to Home Screen, and open Demo Bank from there.";
  } else if (!pushSupported()) {
    text.textContent = "This browser can't show alerts. Keep the app open; the call appears here.";
  } else if (Notification.permission === "denied") {
    text.textContent =
      "Alerts are blocked in your phone settings. Keep the app open; the call appears here.";
  } else if (Notification.permission === "granted" && device?.alerts) {
    text.textContent = "Alerts are on. Your bank can reach you if a transfer needs checking.";
  } else {
    text.textContent = "Allow alerts so your bank can reach you if a transfer needs checking.";
    allow.classList.remove("hidden");
  }
}

function base64UrlToBytes(value) {
  const padded = (value + "=".repeat((4 - (value.length % 4)) % 4))
    .replaceAll("-", "+")
    .replaceAll("_", "/");
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

async function allowAlerts() {
  // requestPermission must run directly from the tap: phones refuse it otherwise.
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    renderAlerts(null);
    return;
  }
  try {
    const registration = await navigator.serviceWorker.ready;
    const subscription =
      (await registration.pushManager.getSubscription()) ||
      (await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: base64UrlToBytes(pushKey),
      }));
    await api("/api/devices/me/push", {
      method: "PUT",
      body: JSON.stringify(subscription.toJSON()),
    });
    renderAlerts({ alerts: true });
  } catch (error) {
    $("alerts-text").textContent = `Could not turn on alerts: ${error.message}`;
  }
}

// --- Bank call ---------------------------------------------------------------------------------

// What the call is about, fetched once per call: shown on the banner and the call screen.
const callAbout = new Map();
function describeCall(callId) {
  if (!callAbout.has(callId)) {
    callAbout.set(callId, (async () => {
      try {
        const calls = await api("/api/devices/me/calls");
        const call = calls.find((c) => c.id === callId);
        if (!call) return "This call has ended.";
        const transfer = await api(`/api/transfers/${encodeURIComponent(call.transfer_id)}`);
        return `About your transfer of ${rupees(transfer.amount)}`;
      } catch {
        return "About your recent transfer"; // the call still works without the amount
      }
    })());
  }
  return callAbout.get(callId);
}

function bannerShown() {
  return !$("call-banner").classList.contains("hidden");
}

function showCallBanner(callId) {
  if (!callId || seenCalls.has(callId) || !$("screen-call").classList.contains("hidden")) return;
  if (bannerShown() && currentCallId === callId) return;
  currentCallId = callId;
  $("heads-up-about").textContent = "About your recent transfer";
  describeCall(callId).then((about) => {
    if (currentCallId === callId) $("heads-up-about").textContent = about;
  });
  $("call-banner").classList.remove("is-leaving", "hidden");
  startRinging();
}

// The banner leaves the way it came (up), then hides.
function hideCallBanner() {
  const banner = $("call-banner");
  if (!bannerShown() || banner.classList.contains("is-leaving")) return;
  banner.classList.add("is-leaving");
  const done = () => {
    banner.classList.remove("is-leaving");
    banner.classList.add("hidden");
  };
  banner.addEventListener("animationend", done, { once: true });
  setTimeout(done, 400); // in case no animation runs
}

async function openCall(callId) {
  if (!callId) return;
  currentCallId = callId;
  seenCalls.add(callId);
  $("call-error").textContent = "";
  const about = await describeCall(callId);
  const fromBanner = bannerShown();
  const swap = () => {
    $("call-banner").classList.remove("is-leaving");
    $("call-banner").classList.add("hidden");
    $("call-about").textContent = about;
    show("call");
  };
  // Where the browser can, the banner grows into the full call screen.
  if (fromBanner && document.startViewTransition && !reduceMotion.matches) {
    document.documentElement.classList.add("morphing");
    const transition = document.startViewTransition(swap);
    transition.finished.finally(() => document.documentElement.classList.remove("morphing"));
  } else {
    swap();
  }
  if (about !== "This call has ended.") startRinging();
  else stopRinging();
}

// Answer or decline straight from the banner, without opening the call screen first.
function answerFromBanner(answer) {
  if (!currentCallId) return;
  seenCalls.add(currentCallId);
  hideCallBanner();
  answerCall(answer); // synchronously, inside the tap: phones only start audio from a tap
}

async function answerCall(answer) {
  stopRinging();
  $("call-error").textContent = "";
  const audio = answer === "answer" ? createAudio() : null; // inside the tap, before any await
  try {
    await api(`/api/calls/${encodeURIComponent(currentCallId)}/answer`, {
      method: "POST",
      body: JSON.stringify({ answer }),
    });
  } catch (error) {
    audio?.close();
    $("call-error").textContent = error.message;
    return;
  }
  if (answer === "answer") startLive(currentCallId, audio);
  else show("call-declined");
}

// --- Live voice check --------------------------------------------------------------------------

const OUTCOMES = {
  cleared: ["ok", "Transfer going ahead", "Thank you. Your transfer is going ahead."],
  clear_pending_ack: ["", "Confirming with a bank officer",
    "Thank you. A bank officer will confirm this large transfer shortly, then it goes ahead."],
  escalated: ["warn", "Transfer stays paused",
    "Your money is safe in your account. The transfer stays paused until a bank officer checks it with you."],
  declined_consent: ["warn", "Transfer stays paused",
    "No problem. The transfer stays paused and a bank officer will contact you."],
};
let liveCall = null;
let liveVisual = null;
let liveTimer = 0;
let liveOutcome = null;
let liveAttempt = { cancelled: false };
const latencies = [];

const UPI_OUTCOMES = {
  cleared: ["ok", "UPI ID verified", "Thank you. This UPI ID is now verified: you can pay again."],
  escalated: ["warn", "Payment stays stopped",
    "Your money is safe in your account. Payments to this UPI ID stay stopped until a bank officer checks it with you."],
  declined_consent: ["warn", "Payment stays stopped",
    "No problem. Payments to this UPI ID stay stopped and a bank officer will contact you."],
};
let callKind = null; // "upi" when the call is about a declined UPI payment

function showOutcome(outcome, message) {
  const upi = callKind === "upi";
  const [tone, title, text] =
    (upi && UPI_OUTCOMES[outcome]) || OUTCOMES[outcome] || OUTCOMES.escalated;
  $("upi-pay-again").classList.toggle("hidden", !(upi && outcome === "cleared" && lastUpi));
  $("outcome-banner").className = `banner ${tone}`;
  $("outcome-banner").textContent = title;
  $("outcome-message").textContent = message || text;
  show("outcome");
}

// Live transcription chunks often drop the space between words: put it back (as the server does).
function joinChunks(before, chunk) {
  if (before && chunk && !/\s$/.test(before) && !/^[\s.,!?;:)\u0964]/.test(chunk)) return `${before} ${chunk}`;
  return before + chunk;
}

function addTranscript(speaker, text, final) {
  const list = $("live-transcript");
  let item = list.querySelector(`li.partial.${speaker}`);
  if (!item) {
    item = document.createElement("li");
    item.className = `${speaker} partial`;
    item.dataset.text = "";
    list.append(item);
  }
  if (final) {
    item.textContent = text;
    item.classList.remove("partial");
  } else {
    item.dataset.text = joinChunks(item.dataset.text, text);
    item.textContent = item.dataset.text;
  }
  list.scrollTop = list.scrollHeight;
}

function startCallTimer() {
  clearInterval(liveTimer);
  const began = Date.now();
  const tick = () => {
    const seconds = Math.floor((Date.now() - began) / 1000);
    $("live-timer").textContent =
      `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  };
  tick();
  liveTimer = setInterval(tick, 1000);
}

// The label stays "Mute" whether on or off, as on a phone's own call screen; the pressed state (dark
// fill, the slash, aria-pressed) says it is on. Flipping the label too would read "Unmute, pressed".
function setPressed(id, pressed) {
  $(id).setAttribute("aria-pressed", String(pressed));
}

function toggleMute() {
  const muted = $("live-mute").getAttribute("aria-pressed") !== "true";
  liveCall?.setMuted(muted);
  setPressed("live-mute", muted);
}

function toggleLouder() {
  const louder = $("live-louder").getAttribute("aria-pressed") !== "true";
  liveCall?.setLouder(louder);
  setPressed("live-louder", louder);
}

function onLiveMessage(data) {
  if (data.type === "started") {
    callKind = data.kind || null;
    $("live-status").textContent = "Connected";
    startCallTimer();
    $("live-tap").classList.add("hidden"); // the voice check has started: finish it by voice
  }
  else if (data.type === "transcript") addTranscript(data.speaker, data.text, data.final);
  else if (data.type === "assessment") {
    const signals = data.signals?.length ? `; ${data.signals.join(", ")}` : "";
    $("hud-risk").textContent =
      data.status === "ok" ? `${data.level} (verified)${signals}` : "not verified: staff review";
    $("hud-emotion").textContent = data.emotion_cue || "none";
  } else if (data.type === "outcome") {
    liveOutcome = data.outcome;
    $("live-status").textContent = "Finishing…";
  } else if (data.type === "ended") {
    liveOutcome = data.outcome || liveOutcome;
  }
}

function onLatency(ms) {
  latencies.push(ms);
  const recent = latencies.slice(-5).map((v) => `${(v / 1000).toFixed(1)} s`).join(", ");
  const average = latencies.reduce((a, b) => a + b, 0) / latencies.length / 1000;
  $("hud-latency").textContent = `${recent} (average ${average.toFixed(1)} s)`;
}

async function startLive(callId, audio) {
  liveOutcome = null;
  latencies.length = 0;
  $("live-transcript").replaceChildren();
  $("hud-risk").textContent = "waiting for your consent";
  $("hud-emotion").textContent = "waiting";
  $("hud-latency").textContent = "waiting";
  $("live-status").textContent = "Allow the microphone to talk to your bank";
  $("live-error").textContent = "";
  $("live-tap").classList.remove("hidden");
  $("live-timer").textContent = "00:00";
  setPressed("live-mute", false);
  setPressed("live-louder", false);
  show("live");
  liveVisual ??= createVoiceVisual($("live-visual"));
  liveVisual.connecting();
  const attempt = (liveAttempt = { cancelled: false });
  try {
    const call = await startVoiceCall(callId, {
      isCancelled: () => attempt.cancelled,
      message: onLiveMessage,
      latency: onLatency,
      error: (text) => ($("live-error").textContent = text),
      closed: () => {
        liveCall = null;
        clearInterval(liveTimer);
        liveVisual.stop();
        if (!attempt.cancelled) showOutcome(liveOutcome || "escalated");
      },
    }, audio);
    liveCall = call;
    call.setMuted($("live-mute").getAttribute("aria-pressed") === "true"); // pressed while connecting
    call.setLouder($("live-louder").getAttribute("aria-pressed") === "true");
    liveVisual.attach(call);
  } catch (error) {
    liveVisual.stop();
    if (attempt.cancelled) return;
    if (!(error instanceof MicUnavailable)) throw error;
    // Often the scammer's call is holding the microphone. The money stays paused either way.
    let notice = "";
    try {
      const busy = await api(`/api/calls/${encodeURIComponent(callId)}/busy`, {
        method: "POST",
        body: JSON.stringify({ reason: error.reason }),
      });
      notice = busy.message;
    } catch {
      /* still offer the tap check */
    }
    startTap(callId, notice);
  }
}

// --- Tap check -----------------------------------------------------------------------------------

async function startTap(callId, notice = "") {
  $("tap-error").textContent = "";
  $("tap-notice").textContent = notice;
  $("tap-notice").classList.toggle("hidden", !notice);
  let form;
  try {
    form = await api(`/api/calls/${encodeURIComponent(callId)}/tap-check`);
    callKind = form.kind || null;
  } catch (error) {
    $("tap-error").textContent = error.message;
    show("tap");
    return;
  }
  $("tap-intro").textContent = form.intro;
  const answers = [];
  const steps = [
    { question: form.consent.question, options: [form.consent.yes, form.consent.no] },
    ...form.questions,
  ];

  function render(index) {
    $("tap-progress").textContent = index ? `${index} of ${form.questions.length}` : "";
    $("tap-question").textContent = steps[index].question;
    const box = $("tap-options");
    box.replaceChildren();
    steps[index].options.forEach((text, choice) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = text;
      button.className = choice === 0 && index === 0 ? "primary" : "";
      button.addEventListener("click", () => choose(index, choice));
      box.append(button);
    });
  }

  async function submit(consent) {
    $("tap-options").replaceChildren();
    $("tap-question").textContent = "";
    $("tap-progress").textContent = "Checking with your bank…";
    try {
      const result = await api(`/api/calls/${encodeURIComponent(callId)}/tap-check`, {
        method: "POST",
        body: JSON.stringify({ consent, answers }),
      });
      showOutcome(result.outcome, result.message);
    } catch (error) {
      $("tap-error").textContent = error.message;
    }
  }

  function choose(index, choice) {
    if (index === 0 && choice === 1) return submit(false);
    if (index > 0) answers.push(choice);
    if (index + 1 < steps.length) render(index + 1);
    else submit(true);
  }

  render(0);
  show("tap");
}

async function pollCalls() {
  if (!customer || document.hidden) return;
  try {
    const calls = await api("/api/devices/me/calls");
    if (calls.length) showCallBanner(calls[0].id);
    else if (bannerShown()) {
      // The bank stopped calling (answered elsewhere, or missed): the banner goes, like a phone's.
      stopRinging();
      hideCallBanner();
    }
  } catch {
    // Offline or unregistered: try again on the next tick.
  }
}

// --- Banking -----------------------------------------------------------------------------------

async function loadCustomer(id) {
  customer = await api(`/api/customers/${encodeURIComponent(id)}`);
  $("customer-name").textContent = customer.name;
  $("balance").textContent = rupees(customer.accounts[0].balance);

  const fdList = $("fd-list");
  fdList.replaceChildren();
  for (const fd of customer.fds) {
    const li = document.createElement("li");
    const amount = document.createElement("span");
    amount.className = "money";
    amount.textContent = rupees(fd.principal);
    const status = document.createElement("span");
    status.className = "muted";
    status.textContent = fd.status;
    const label = document.createElement("span");
    label.append(amount, " ", status);
    li.append(label);
    if (fd.status === "active") {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Close FD early";
      button.addEventListener("click", () => closeFd(fd.id));
      li.append(button);
    }
    fdList.append(li);
  }

  const payeeSelect = $("send-payee");
  payeeSelect.replaceChildren();
  renderUpiPicks();
  for (const p of customer.payees.filter((x) => x.kind === "bank")) {
    const option = document.createElement("option");
    option.value = p.id;
    const isNew = Date.now() - new Date(p.added_at).getTime() < 24 * 3600 * 1000;
    option.textContent = `${p.name}, ${p.identifier}${p.kind === "upi" ? " (UPI)" : ""}${isNew ? ", added today" : ""}`;
    option.dataset.kind = p.kind;
    payeeSelect.append(option);
  }
  $("home-error").textContent = "";
  $("send-error").textContent = "";
  loadStatement(); // keeps the home screen's recent activity current
}

async function submitTransfer(body, errorId) {
  $(errorId).textContent = "";
  try {
    const transfer = await api("/api/transfers", {
      method: "POST",
      body: JSON.stringify({ customer_id: customer.id, ...body }),
    });
    currentTransfer = transfer;
    await loadCustomer(customer.id);
    if (transfer.state === "executed") {
      $("done-text").textContent = `${rupees(transfer.amount)} sent.`;
      show("done");
    } else {
      showPaused(transfer);
    }
  } catch (error) {
    $(errorId).textContent = error.message;
  }
}

function closeFd(fdId) {
  const kind = $("send-payee").selectedOptions[0]?.dataset.kind;
  // Scam pattern: break the FD and send the proceeds to a payee. Proceeds go to the selected
  // bank payee; for a UPI payee, they stay in savings.
  submitTransfer({
    entry_point: "app",
    kind: "fd_closure",
    fd_id: fdId,
    payee_id: kind === "bank" ? $("send-payee").value : null,
  }, "home-error");
}

function sendMoney() {
  const option = $("send-payee").selectedOptions[0];
  const isUpi = option?.dataset.kind === "upi";
  submitTransfer({
    entry_point: isUpi ? "upi" : "app",
    kind: isUpi ? "upi" : "bank_transfer",
    payee_id: option?.value,
    amount: Number($("send-amount").value),
  }, "send-error");
}

// --- Pay by UPI (stands in for any UPI app) -----------------------------------------------------

// A made-up new UPI ID (@okdemo is not a real handle), to show the check on stage.
const NEW_UPI = { name: "CBI Verification Cell", id: "cbi.verify@okdemo" };
let lastUpi = null;

function renderUpiPicks() {
  const picks = $("upi-picks");
  picks.replaceChildren();
  // Long-known UPI IDs only (first paid more than a day ago), plus one new ID for the demo.
  const dayAgo = Date.now() - 24 * 3600 * 1000;
  const known = customer.payees
    .filter((p) => p.kind === "upi" && new Date(p.added_at).getTime() < dayAgo)
    .slice(0, 2);
  for (const p of [...known, { name: `New: ${NEW_UPI.id}`, identifier: NEW_UPI.id, isNew: true }]) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = p.name;
    if (p.isNew) button.className = "new";
    button.addEventListener("click", () => {
      $("upi-id").value = p.identifier;
      $("upi-amount").focus();
    });
    picks.append(button);
  }
}

async function payUpi(payment) {
  $("upi-error").textContent = "";
  const body = payment || {
    upi_id: $("upi-id").value.trim(),
    amount: Number($("upi-amount").value),
  };
  if (!body.upi_id || !body.amount) {
    $("upi-error").textContent = "Enter a UPI ID and an amount.";
    return;
  }
  if (body.upi_id === NEW_UPI.id) body.name = NEW_UPI.name;
  try {
    const transfer = await api("/api/upi/payments", {
      method: "POST",
      body: JSON.stringify({ customer_id: customer.id, ...body }),
    });
    lastUpi = { upi_id: body.upi_id, amount: body.amount };
    currentTransfer = transfer;
    await loadCustomer(customer.id);
    if (transfer.state === "executed") {
      $("done-text").textContent = `${rupees(transfer.amount)} paid to ${body.upi_id}.`;
      show("done");
    } else if (transfer.state === "declined_under_review") {
      show("upi");
      $("upi-error").textContent =
        "Your bank has stopped payments to this UPI ID until a safety review is done. " +
        "Your money is safe in your account.";
    } else {
      showPaused(transfer);
    }
  } catch (error) {
    $("upi-error").textContent = error.message;
  }
}

function showPaused(transfer) {
  const copy = PAUSE_COPY[customer.language] || PAUSE_COPY.hinglish;
  const payee = customer.payees.find((p) => p.id === transfer.payee_id);
  const upi = transfer.kind === "upi";
  $("paused-banner").textContent = upi
    ? "UPI payment stopped for a safety check"
    : "Transfer paused for a safety check";
  $("paused-upi-note").classList.toggle("hidden", !upi);
  $("paused-amount").textContent = rupees(transfer.amount);
  $("paused-to").textContent = payee ? `to ${payee.name} (${payee.identifier})` : "FD closure";
  $("paused-question").textContent = copy.question;
  $("answer-yes").textContent = `${copy.yes} / Yes`;
  $("answer-no").textContent = `${copy.no} / No`;
  $("paused-officers").textContent = copy.officers;
  show("paused");
}

async function answerPause(value) {
  try {
    await api(`/api/transfers/${currentTransfer.id}/pause-answer`, {
      method: "POST",
      body: JSON.stringify({ answer: value }),
    });
  } catch {
    /* a double tap: the first answer stands, and the money stays paused either way */
  }
  show("waiting");
}

async function addPayee() {
  try {
    await api(`/api/customers/${customer.id}/payees`, {
      method: "POST",
      body: JSON.stringify({
        name: $("payee-name").value,
        kind: $("payee-kind").value,
        identifier: $("payee-identifier").value,
      }),
    });
    $("payee-name").value = "";
    $("payee-identifier").value = "";
    await loadCustomer(customer.id);
  } catch (error) {
    $("send-error").textContent = error.message;
  }
}

// --- Account statement -------------------------------------------------------------------------

// A transfer that is paused, held or stopped moved no money: its note gets the case's colour.
const STATUS_TONE = {
  cooling_off: "cooling_off",
  declined_pending_verify: "cooling_off",
  declined_under_review: "cooling_off",
  held: "hold_confirmed",
};

const dayKey = (iso) => new Date(iso).toDateString();
const timeOf = (iso) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

function dayLabel(iso) {
  const day = new Date(iso);
  const today = new Date();
  const yesterday = new Date(today.getTime() - 24 * 3600 * 1000);
  if (day.toDateString() === today.toDateString()) return "Today";
  if (day.toDateString() === yesterday.toDateString()) return "Yesterday";
  return day.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

function statementRow(entry, when) {
  const li = document.createElement("li");
  if (!entry.done) li.className = "not-done";
  const main = document.createElement("span");
  main.className = "st-main";
  const title = document.createElement("span");
  title.className = "st-title";
  title.textContent = entry.title;
  const meta = document.createElement("span");
  meta.className = "st-meta";
  meta.textContent = `${when}, ${entry.channel}`;
  main.append(title, meta);
  const side = document.createElement("span");
  side.className = "st-side";
  const amount = document.createElement("span");
  amount.className = `money st-amount ${entry.amount > 0 ? "in" : "out"}`;
  amount.textContent = `${entry.amount > 0 ? "+" : "−"}${rupees(Math.abs(entry.amount))}`;
  side.append(amount);
  if (entry.status) {
    const note = document.createElement("span");
    note.className = `badge ${STATUS_TONE[entry.state] || ""}`;
    note.textContent = entry.status;
    side.append(note);
  }
  li.append(main, side);
  return li;
}

function renderStatement(data) {
  $("statement-balance").textContent = rupees(data.balance);
  const days = $("statement-days");
  days.replaceChildren();
  let list = null;
  let current = "";
  for (const entry of data.entries) {
    if (dayKey(entry.at) !== current) {
      current = dayKey(entry.at);
      const group = document.createElement("section");
      group.className = "statement-day";
      const heading = document.createElement("h2");
      heading.textContent = dayLabel(entry.at);
      list = document.createElement("ul");
      list.className = "list statement-list";
      group.append(heading, list);
      days.append(group);
    }
    list.append(statementRow(entry, timeOf(entry.at)));
  }
  $("statement-empty").classList.toggle("hidden", data.entries.length > 0);
  $("recent-list").replaceChildren(
    ...data.entries.slice(0, 3).map((entry) => statementRow(entry, dayLabel(entry.at))),
  );
}

async function loadStatement() {
  $("statement-error").textContent = "";
  try {
    renderStatement(await api("/api/devices/me/statement"));
  } catch (error) {
    $("statement-error").textContent = error.message;
  }
}

// --- Start -------------------------------------------------------------------------------------

async function enterApp(customerId, device) {
  await loadCustomer(customerId);
  renderAlerts(device);
  show("home");
  const callFromLink = new URLSearchParams(location.search).get("call");
  if (callFromLink) {
    history.replaceState(null, "", "/customer/");
    openCall(callFromLink);
  } else {
    pollCalls();
  }
}

async function init() {
  $("register-send").addEventListener("click", sendCode);
  $("register-verify").addEventListener("click", verifyCode);
  $("register-resend").addEventListener("click", sendCode);
  $("register-back").addEventListener("click", showRegister);
  $("register-join-open").addEventListener("click", openJoin);
  $("register-step-join").addEventListener("submit", joinDemo);
  $("join-back").addEventListener("click", showRegister);
  $("switch-customer").addEventListener("click", switchCustomer);
  $("alerts-allow").addEventListener("click", allowAlerts);
  $("send-button").addEventListener("click", sendMoney);
  $("upi-button").addEventListener("click", () => payUpi());
  $("upi-pay-again").addEventListener("click", () => payUpi(lastUpi));
  $("payee-button").addEventListener("click", addPayee);
  $("answer-yes").addEventListener("click", () => answerPause("yes"));
  $("answer-no").addEventListener("click", () => answerPause("no"));
  $("call-banner-open").addEventListener("click", () => openCall(currentCallId));
  $("heads-up-answer").addEventListener("click", () => answerFromBanner("answer"));
  $("heads-up-decline").addEventListener("click", () => answerFromBanner("decline"));
  $("call-answer").addEventListener("click", () => answerCall("answer"));
  $("call-decline").addEventListener("click", () => answerCall("decline"));
  $("call-tap").addEventListener("click", () => {
    stopRinging();
    startTap(currentCallId);
  });
  $("live-hangup").addEventListener("click", () => liveCall?.hangUp());
  $("live-mute").addEventListener("click", toggleMute);
  $("live-louder").addEventListener("click", toggleLouder);
  $("live-tap").addEventListener("click", () => {
    liveAttempt.cancelled = true;
    liveCall?.hangUp(); // never a voice check and a tap check side by side
    startTap(currentCallId);
  });
  for (const tab of $("tabbar").querySelectorAll("button")) {
    tab.addEventListener("click", () => show(tab.dataset.tab, { fromTab: true }));
  }
  $("recent-all").addEventListener("click", () => show("statement", { fromTab: true }));
  for (const button of document.querySelectorAll(".back-home")) {
    button.addEventListener("click", async () => {
      await loadCustomer(customer.id);
      show("home");
    });
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/customer/sw.js", { scope: "/customer/" }).catch(() => {});
    navigator.serviceWorker.addEventListener("message", (event) => {
      if (event.data?.type === "bank-call") showCallBanner(event.data.call_id);
      if (event.data?.type === "open-call") openCall(event.data.call_id);
    });
  }
  setInterval(pollCalls, 5000);

  const [config, key, me] = await Promise.all([
    api("/api/config").catch(() => ({})),
    api("/api/push/public-key").catch(() => ({ key: null })),
    api("/api/devices/me"),
  ]);
  callbackNumber = config.callback_number || "";
  fillCallbackNumbers();
  pushKey = key.key;
  if (me.device) await enterApp(me.customer.id, me.device);
  else await showRegister();
}

init();
