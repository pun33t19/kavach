// Staff console (fraud-ops / manager / teller). Every hold or release is two calls: mint a
// single-use confirmation token for this case and action, then send it to the hold executor.
import { rupees } from "/shared/i18n.js";
import { createAudio, startVoiceCall } from "/customer/voice.js";
import { createVoiceVisual } from "/customer/voice-visual.js";

const $ = (id) => document.getElementById(id);
let me = null;
const seenCases = new Set(); // case ids already shown, so only a new case animates in
let queuePrimed = false;
let selectedCaseId = null; // the case the teller last clicked
let shownCaseId = null; // the case on screen: every action acts on this one, never another
let pollTimer = null;
let lastQueue = "";

const ROLE_LABELS = {
  teller: "Teller",
  branch_manager: "Branch manager",
  fraud_ops: "Fraud-ops officer",
};
const KIND_LABELS = {
  fd_closure: "FD premature closure",
  bank_transfer: "Bank transfer (NEFT/RTGS)",
  upi: "UPI payment",
};
const STATE_LABELS = {
  open: "Open",
  hold_confirmed: "Hold confirmed",
  released: "Released",
  cleared: "Cleared by Kavach",
  clear_pending_ack: "Needs acknowledgement",
};
const CHECK_LABELS = {
  consent: "asking for consent",
  in_progress: "in progress",
  cleared: "cleared (verified low risk)",
  clear_pending_ack: "verified low risk, waiting for a staff acknowledgement",
  escalated: "escalated to staff",
  declined_consent: "customer declined consent",
};
const CHANNEL_LABELS = {
  voice: "voice call",
  tap: "tap answers",
  pause_answer: "pause screen",
  branch: "counter check",
};
const ACTION_LABELS = {
  case_opened: "Case opened",
  teller_observed_on_call: "Teller saw the customer on a phone call",
  hold_confirmed: "Hold confirmed",
  hold_released: "Hold released",
  bank_call_placed: "Bank call placed",
  bank_call_answered: "Bank call answered",
  bank_call_declined: "Bank call declined",
  bank_call_busy: "Bank call: line busy",
  check_escalated: "Kavach check escalated",
  check_declined_consent: "Customer declined the check",
  check_cleared: "Kavach check cleared",
  check_clear_pending_ack: "Kavach check verified low, awaiting acknowledgement",
  clear_acknowledged: "Clear acknowledged",
  no_answer: "No answer after all retries",
  trusted_contact_sent: "Trusted contact alerted on WhatsApp",
  packet_sent: "1930 packet summary sent on WhatsApp",
};
// Codes the system writes as a reason, in words. A reason a staff member typed is shown as typed.
const REASON_LABELS = {
  risk_high: "high risk",
  not_verified_low: "not a verified low risk, so it cannot clear",
  earlier_concern: "an earlier answer raised concern",
  assessment_timeout: "the risk check took too long",
  screening_unavailable: "screening was unavailable",
  no_consent: "no consent",
  teller_observed_on_call: "the teller saw the customer on a call",
  call_ended_without_decision: "the call ended before a decision",
  with_staff: "the transfer was already with staff",
  insufficient_balance: "the balance no longer covers it",
  customer_answered_yes: "the customer tapped YES on the pause screen",
  busy: "microphone busy",
  denied: "microphone blocked",
  unsupported: "no microphone on this device",
};
const ALERT_KINDS = { trusted_contact: "Trusted-contact alert", packet: "1930 packet summary" };

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && me) {
    signedOut("Your session ended. Please sign in again.");
  }
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? "Please check the form." : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

function showScreen(name) {
  $("screen-login").classList.toggle("hidden", name !== "login");
  $("screen-console").classList.toggle("hidden", name !== "console");
}

function signedOut(message = "") {
  me = null;
  selectedCaseId = null;
  shownCaseId = null;
  assistantSession = null; // the next person starts their own conversation
  $("assistant-log").replaceChildren();
  $("assistant").classList.add("hidden");
  lastQueue = "";
  clearInterval(pollTimer);
  $("login-error").textContent = message;
  showScreen("login");
}

function signedIn(staff) {
  me = staff;
  $("me").textContent = `${staff.name}, ${ROLE_LABELS[staff.role] || staff.role}, ${staff.branch}`;
  showScreen("console");
  refreshQueue();
  clearInterval(pollTimer);
  pollTimer = setInterval(refreshQueue, 5000);
}

async function login(event) {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    const staff = await api("/api/staff/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("login-username").value,
        password: $("login-password").value,
      }),
    });
    $("login-password").value = "";
    signedIn(staff);
  } catch (error) {
    $("login-error").textContent = error.message;
  }
}

async function logout() {
  await api("/api/staff/logout", { method: "POST" }).catch(() => {});
  signedOut();
}

async function refreshOpenCase() {
  // Keeps delivery statuses and new actions on the open case current.
  if (!me || !selectedCaseId) return;
  try {
    renderCase(await api(`/api/staff/cases/${encodeURIComponent(selectedCaseId)}`));
  } catch {
    /* the next tick tries again */
  }
}

async function refreshQueue() {
  if (!me) return;
  refreshOpenCase();
  let cases;
  try {
    cases = await api("/api/staff/cases");
  } catch {
    return;
  }
  if (queueFilter === "branch-holds") {
    // A branch manager's queue: holds placed at the counter, waiting for release or keep.
    cases = cases.filter((c) => c.entry_point === "branch" && c.state === "hold_confirmed");
  }
  // Re-render only when something changed, so a click is never lost to a rebuild mid-press.
  const snapshot = JSON.stringify([cases, selectedCaseId, queueFilter]);
  if (snapshot === lastQueue) return;
  lastQueue = snapshot;
  const list = $("queue");
  list.replaceChildren();
  $("queue-empty").classList.toggle("hidden", cases.length > 0);
  for (const c of cases) {
    const item = document.createElement("li");
    if (queuePrimed && !seenCases.has(c.id)) item.classList.add("is-new"); // slides in once
    seenCases.add(c.id);
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-current", String(c.id === selectedCaseId));
    const top = document.createElement("span");
    top.className = "row spread";
    const name = document.createElement("strong");
    name.textContent = `${c.customer_name}, ${c.customer_age}`;
    const badge = document.createElement("span");
    const noAnswer = c.no_answer && c.state === "open";
    badge.className = `badge ${noAnswer ? "no-answer" : c.priority && c.state === "open" ? "priority" : c.state}`;
    badge.textContent = noAnswer
      ? "No answer"
      : c.priority && c.state === "open"
        ? "Priority"
        : STATE_LABELS[c.state] || c.state;
    top.append(name, badge);
    const detail = document.createElement("span");
    detail.className = "muted";
    const atCounter = c.entry_point === "branch" && c.state === "open";
    detail.textContent =
      `${KIND_LABELS[c.kind] || c.kind}, ${rupees(c.amount)}` +
      (atCounter ? ", at the counter: Kavach check recommended" : "");
    button.append(top, detail);
    button.addEventListener("click", () => openCase(c.id));
    item.append(button);
    list.append(item);
  }
  queuePrimed = true;
}

async function openCase(caseId) {
  selectedCaseId = caseId;
  $("case-error").textContent = "";
  try {
    renderCase(await api(`/api/staff/cases/${encodeURIComponent(caseId)}`));
    revealCase();
  } catch (error) {
    $("case-error").textContent = error.message;
  }
  refreshQueue();
}

// Opening a case: the card settles in (180ms) so the switch from one case to another is visible.
// Only on a teller's click, never on the 5-second refresh.
function revealCase() {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // One column (tablet, phone): the card is below the queue, so bring it into view.
  if (window.matchMedia("(max-width: 60rem)").matches) {
    $("case").scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
  }
  $("case").animate(
    still ? [{ opacity: 0.4 }, { opacity: 1 }] : [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
    { duration: 180, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
  );
}

// --- Counter check at the branch (ticket #7) ----------------------------------------------------

let queueFilter = "all";
let counterCall = null;
let counterVisual = null;
let counterCaseId = null;
const RISK_LABELS = { low: "low", medium: "medium", high: "high" };

function renderCounter(c) {
  const live = counterCall && counterCaseId === c.id;
  const show = live || (c.transfer.entry_point === "branch" && c.state === "open");
  $("counter-panel").classList.toggle("hidden", !show);
  $("counter-start").classList.toggle("hidden", Boolean(live));
  $("counter-stop").classList.toggle("hidden", !live);
  const onCall = (c.teller_signals || []).length > 0;
  $("counter-on-call").checked = onCall;
  $("counter-on-call").disabled = onCall; // once seen, it stays: it cannot be switched off
  $("counter-step-away").classList.toggle("hidden", !onCall);
  const list = $("teller-signals");
  list.replaceChildren();
  for (const s of c.teller_signals || []) {
    const li = document.createElement("li");
    const type = document.createElement("strong");
    type.textContent = s.type.replaceAll("_", " ");
    const quote = document.createElement("q");
    quote.textContent = s.evidence;
    const cites = document.createElement("div");
    cites.className = "cites";
    const link = document.createElement("a");
    link.textContent = `${s.advisory.issuer}, ${s.advisory.date}`;
    link.href = s.advisory.url;
    link.target = "_blank";
    link.rel = "noopener";
    cites.append("Cites: ", link);
    li.append(type, " ", quote, cites);
    list.append(li);
  }
}

function addCounterLine(speaker, text) {
  const li = document.createElement("li");
  li.className = speaker;
  li.textContent = `${speaker === "kavach" ? "Kavach" : "Customer"}: ${text}`;
  $("counter-transcript").append(li);
  li.scrollIntoView({ block: "nearest" });
}

function onCounterMessage(data) {
  if (data.type === "started") $("counter-status").textContent = "Kavach is talking with the customer.";
  else if (data.type === "transcript" && data.final) addCounterLine(data.speaker, data.text);
  else if (data.type === "assessment") {
    $("counter-risk").textContent =
      data.status === "ok" ? `${RISK_LABELS[data.level] || data.level} (verified)` : "not verified: your review";
    if (data.staff_prompt) $("counter-prompt").textContent = data.staff_prompt;
  } else if (data.type === "safety_flag") {
    $("counter-status").textContent = "Model Armor blocked an attempt to steer Kavach. The check goes to staff.";
  } else if (data.type === "outcome") {
    $("counter-status").textContent = `Outcome: ${CHECK_LABELS[data.outcome] || data.outcome}`;
  }
}

async function startCounterCheck() {
  const caseId = shownCaseId;
  const ctx = createAudio(); // inside the tap: tablets only start audio from a gesture
  counterCaseId = caseId;
  $("counter-transcript").replaceChildren();
  $("counter-risk").textContent = "waiting";
  $("counter-prompt").textContent = "waiting";
  $("counter-status").textContent = "Connecting…";
  counterVisual ??= createVoiceVisual($("counter-visual"));
  counterVisual.connecting();
  $("counter-visual").classList.remove("hidden");
  try {
    counterCall = await startVoiceCall(
      caseId,
      {
        message: onCounterMessage,
        error: (text) => ($("counter-status").textContent = text),
        closed: () => {
          counterCall = null;
          counterVisual.stop();
          refreshOpenCase();
        },
      },
      ctx,
      `/api/staff/cases/${encodeURIComponent(caseId)}/voice`,
    );
    counterVisual.attach(counterCall);
    refreshOpenCase();
  } catch (error) {
    counterCall = null;
    counterVisual.stop();
    $("counter-status").textContent =
      error.reason === "denied" ? "Allow the microphone to run the check." : "The microphone is not available.";
  }
}

async function markOnCall() {
  if (!$("counter-on-call").checked) return;
  try {
    renderCase(
      await api(`/api/staff/cases/${encodeURIComponent(shownCaseId)}/observations`, {
        method: "POST",
        body: JSON.stringify({ on_call: true }),
      }),
    );
  } catch (error) {
    $("counter-on-call").checked = false;
    $("case-error").textContent = error.message;
  }
}

function renderCase(c) {
  // A response for a case the teller has since moved away from (a slow 5-second refresh, or an
  // action that finished after a click elsewhere) is dropped, so the screen never shows one case
  // while the buttons act on another.
  if (c.id !== selectedCaseId) return;
  if (c.id !== shownCaseId) $("release-reason").value = ""; // a reason belongs to one case
  shownCaseId = c.id;
  const t = c.transfer;
  renderCounter(c);
  $("case-placeholder").classList.add("hidden");
  $("case").classList.remove("hidden");
  const caseId = document.createElement("span");
  caseId.className = "case-id"; // "K-6aa9459b" wraps as one piece, never at its hyphen
  caseId.textContent = c.id;
  $("case-title").replaceChildren("Case ", caseId);
  $("case-state").className = `badge ${c.state}`;
  $("case-state").textContent = STATE_LABELS[c.state] || c.state;
  $("case-customer").textContent =
    `${c.customer.name}, ${c.customer.age}, language: ${c.customer.language}`;
  $("case-transfer").textContent =
    `${KIND_LABELS[t.kind] || t.kind} via ${t.entry_point}, ${t.state.replaceAll("_", " ")}`;
  $("case-amount").textContent = rupees(t.amount);
  const UPI_STATE = {
    review: "; UPI ID under review: payments to it are stopped",
    blocked: "; UPI ID blocked by staff",
    verified: "; UPI ID verified: the customer can pay it again",
  };
  $("case-payee").textContent = c.payee
    ? `${c.payee.name} (${c.payee.identifier})${UPI_STATE[c.payee.upi_state] || ""}`
    : "Customer's own savings account";
  $("case-contact").textContent = c.customer.trusted_contact_name
    ? `${c.customer.trusted_contact_name} (${c.customer.trusted_contact_relation})`
    : "None on file";

  const reasons = $("case-reasons");
  reasons.replaceChildren();
  for (const reason of t.flag_reasons) {
    const li = document.createElement("li");
    li.textContent = reason;
    reasons.append(li);
  }
  for (const r of c.related_cases || []) {
    const li = document.createElement("li");
    li.textContent = `Linked to case ${r.case_id} (${r.why})`;
    reasons.append(li);
  }

  renderCheck(c.checks || []);
  renderProtect(c);
  $("ack-panel").classList.toggle("hidden", c.state !== "clear_pending_ack");

  const canRelease = me.can.includes("release");
  $("hold-panel").classList.toggle("hidden", c.state !== "open");
  $("release-panel").classList.toggle("hidden", !(c.state === "hold_confirmed" && canRelease));
  $("release-not-allowed").classList.toggle(
    "hidden",
    !(c.state === "hold_confirmed" && !canRelease),
  );

  const actions = $("case-actions");
  actions.replaceChildren();
  for (const a of c.actions) {
    const li = document.createElement("li");
    const when = new Date(a.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
    const who = a.actor_role ? `${a.actor_name} (${ROLE_LABELS[a.actor_role] || a.actor_role})` : a.actor_name;
    let text = `${ACTION_LABELS[a.action] || a.action} by ${who}`;
    const reason = a.detail && a.detail.reason;
    const coded = a.action === "check_escalated" || a.action === "bank_call_busy";
    if (reason) text += coded && REASON_LABELS[reason] ? `: ${REASON_LABELS[reason]}` : `, reason: "${reason}"`;
    const time = document.createElement("time");
    time.dateTime = a.at;
    time.textContent = when;
    li.append(time, " ", text);
    actions.append(li);
  }
}

function renderProtect(c) {
  const allowed = c.state === "hold_confirmed" || Boolean(c.no_answer);
  $("protect-panel").classList.toggle("hidden", !allowed && !(c.alerts || []).length);
  $("protect-recommend").classList.toggle("hidden", !(c.no_answer && c.state === "open"));
  for (const id of ["alert-contact", "packet-contact", "packet-customer"]) $(id).disabled = !allowed;
  $("packet-link").href = `/staff/packet.html?case=${encodeURIComponent(c.id)}`;
  const list = $("alert-list");
  list.replaceChildren();
  for (const a of c.alerts || []) {
    if (!ALERT_KINDS[a.kind]) continue;
    const li = document.createElement("li");
    const status = document.createElement("span");
    status.className = `status ${a.status}`;
    status.textContent = a.status;
    const via = VIA[a.provider] || a.provider;
    li.append(`${ALERT_KINDS[a.kind]} to ${a.to_masked} via ${via}: `, status);
    if (a.error) li.append(` (${a.error})`);
    list.append(li);
  }
}

const VIA = {
  outbox: "demo outbox", meta: "WhatsApp", twilio: "WhatsApp", twilio_sms: "SMS", email: "email",
};

async function protectAction(button, path, body) {
  $("case-error").textContent = "";
  button.disabled = true;
  const caseId = encodeURIComponent(shownCaseId);
  try {
    await api(`/api/staff/cases/${caseId}/${path}`, {
      method: "POST",
      body: JSON.stringify(body || {}),
    });
    renderCase(await api(`/api/staff/cases/${caseId}`));
  } catch (error) {
    $("case-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

// "2024-10-06" as "6 Oct 2024": reads the Indian way and never breaks at a hyphen.
function citedOn(date) {
  const d = new Date(date);
  if (Number.isNaN(d.getTime())) return date;
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

function renderCheck(checks) {
  const panel = $("check-panel");
  const check = checks.length ? checks[checks.length - 1] : null;
  panel.classList.toggle("hidden", !check);
  if (!check) return;
  const a = check.assessment;
  const level = a ? (a.status === "ok" ? `${a.level} risk (verified)` : "not verified") : "no assessment";
  $("check-summary").textContent =
    `${CHANNEL_LABELS[check.channel] || check.channel}: ${CHECK_LABELS[check.state] || check.state}` +
    `, ${level}${a && a.emotion_cue ? `, emotion: ${a.emotion_cue}` : ""}`;
  $("check-prompt").textContent = a?.staff_prompt || "";
  $("check-prompt").classList.toggle("hidden", !a?.staff_prompt);
  const list = $("check-signals");
  list.replaceChildren();
  // Code-made safety flags (e.g. Model Armor blocked an injection): shown apart from the risk
  // signals, which always cite an advisory.
  const FILTERS = { pi_and_jailbreak: "prompt-injection / jailbreak", malicious_uris: "malicious link" };
  for (const f of check.safety_flags || []) {
    const li = document.createElement("li");
    li.className = "safety-flag";
    const title = document.createElement("strong");
    title.textContent = `Safety flag: Model Armor blocked a ${f.filters.map((x) => FILTERS[x] || x).join(", ")} attempt`;
    const quote = document.createElement("q");
    quote.textContent = f.quote;
    const note = document.createElement("div");
    note.className = "cites";
    note.textContent = "This text was not sent to the Risk Specialist. The check went to staff.";
    li.append(title, " ", quote, note);
    list.append(li);
  }
  const advisories = Object.fromEntries((a?.advisories || []).map((x) => [x.id, x]));
  for (const s of a?.signals || []) {
    const li = document.createElement("li");
    const type = document.createElement("strong");
    type.textContent = s.type.replaceAll("_", " ");
    const quote = document.createElement("q");
    quote.textContent = s.evidence;
    const cites = document.createElement("div");
    cites.className = "cites";
    cites.append("Cites: ");
    s.advisory_ids.forEach((id, i) => {
      const adv = advisories[id];
      const link = document.createElement("a");
      link.textContent = adv ? `${adv.issuer}, ${citedOn(adv.date)}` : id;
      if (adv) {
        link.href = adv.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.title = adv.title;
      }
      if (i) cites.append("; ");
      cites.append(link);
    });
    li.append(type, " ", quote, cites);
    list.append(li);
  }
  const ms = check.latency_ms || [];
  $("check-latency").textContent = ms.length
    ? `Voice latency per turn: ${ms.map((v) => `${(v / 1000).toFixed(1)} s`).join(", ")}`
    : "";
}

async function confirmed(action, extra = {}) {
  // Mint a token bound to the case on screen, this action and this staff member, then use it once.
  const caseId = encodeURIComponent(shownCaseId);
  const { token } = await api(`/api/staff/cases/${caseId}/tokens`, {
    method: "POST",
    body: JSON.stringify({ action }),
  });
  const path = action.replaceAll("_", "-"); // ack_clear -> /ack-clear
  return api(`/api/staff/cases/${caseId}/${path}`, {
    method: "POST",
    body: JSON.stringify({ token, ...extra }),
  });
}

async function runAction(button, action, extra) {
  $("case-error").textContent = "";
  button.disabled = true;
  try {
    renderCase(await confirmed(action, extra));
    refreshQueue();
  } catch (error) {
    $("case-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

// --- Ask Kavach: chat with the read-only back-office agent (ticket #12) -------------------------

let assistantSession = null; // the agent's session id for this signed-in staff member
const CASE_ID = /\bK-[0-9a-f]{8}\b/g;

function toggleAssistant(open) {
  $("assistant").classList.toggle("hidden", !open);
  $("assistant-open").setAttribute("aria-expanded", String(open));
  if (open) $("assistant-input").focus();
  else $("assistant-open").focus();
}

// Inline text: **bold**, `code`, and case ids as links that open the case. Text only, never HTML.
function inline(text) {
  const out = document.createDocumentFragment();
  for (const piece of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (!piece) continue;
    if (piece.startsWith("**") && piece.endsWith("**")) {
      const strong = document.createElement("strong");
      strong.append(inline(piece.slice(2, -2))); // the inside has no "**", so this ends
      out.append(strong);
    } else if (piece.startsWith("`") && piece.endsWith("`")) {
      const code = piece.slice(1, -1);
      if (/^K-[0-9a-f]{8}$/.test(code)) {
        out.append(caseLinks(code)); // a case id in backticks is still a link to the case
        continue;
      }
      const element = document.createElement("code");
      element.textContent = code;
      out.append(element);
    } else {
      out.append(caseLinks(piece));
    }
  }
  return out;
}

function caseLinks(text) {
  const out = document.createDocumentFragment();
  let last = 0;
  for (const match of text.matchAll(CASE_ID)) {
    out.append(text.slice(last, match.index));
    const link = document.createElement("button");
    link.type = "button";
    link.className = "link";
    link.textContent = match[0];
    link.addEventListener("click", () => {
      // On a phone the panel covers the whole screen: close it so the case is seen.
      if (window.matchMedia("(max-width: 40rem)").matches) toggleAssistant(false);
      openCase(match[0]);
    });
    out.append(link);
    last = match.index + match[0].length;
  }
  out.append(text.slice(last));
  return out;
}

// The agent answers in Markdown. This draws the parts
// it uses (headings, lists, tables, paragraphs) with DOM nodes, so nothing it says runs as HTML.
function renderAnswer(text) {
  const out = document.createDocumentFragment();
  let list = null;
  let table = null;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const cells = line.startsWith("|") ? line.slice(1, line.endsWith("|") ? -1 : undefined).split("|") : null;
    if (!cells) table = null;
    const bullet = /^([*-]|\d+\.)\s+(.*)$/.exec(line);
    if (!bullet) list = null;
    if (!line || /^-{3,}$/.test(line)) continue;
    if (cells) {
      if (cells.every((c) => /^\s*:?-{2,}:?\s*$/.test(c))) continue; // the header rule
      const header = !table;
      if (header) {
        table = document.createElement("table");
        out.append(table);
      }
      const row = table.insertRow();
      for (const cell of cells) {
        const td = document.createElement(header ? "th" : "td");
        for (const [i, part] of cell.trim().split(/<br\s*\/?>/i).entries()) {
          if (i) td.append(document.createElement("br"));
          td.append(inline(part));
        }
        row.append(td);
      }
    } else if (bullet) {
      const ordered = /\d/.test(bullet[1][0]);
      const item = document.createElement("li");
      item.append(inline(bullet[2]));
      // An indented bullet belongs to the item above it, so "1." and "2." stay one list.
      const parent = raw.length - raw.trimStart().length >= 2 && list?.lastElementChild;
      if (parent) {
        let sub = parent.querySelector(":scope > ul, :scope > ol");
        if (!sub) {
          sub = document.createElement(ordered ? "ol" : "ul");
          parent.append(sub);
        }
        sub.append(item);
        continue;
      }
      if (!list || list.tagName !== (ordered ? "OL" : "UL")) {
        list = document.createElement(ordered ? "ol" : "ul");
        if (ordered) list.start = Number.parseInt(bullet[1], 10); // a list split by a blank line
        out.append(list);
      }
      list.append(item);
    } else if (/^#{1,6}\s/.test(line)) {
      const heading = document.createElement("h4");
      heading.append(inline(line.replace(/^#+\s*/, "")));
      out.append(heading);
    } else {
      const paragraph = document.createElement("p");
      paragraph.append(inline(line));
      out.append(paragraph);
    }
  }
  return out;
}

function addAssistantLine(who, content) {
  const item = document.createElement("li");
  item.className = who === "staff" ? "from-staff" : "from-kavach";
  if (typeof content === "string") item.textContent = content;
  else item.append(content);
  const log = $("assistant-log");
  log.append(item);
  // A long answer opens at its first line, not its last; anything else keeps the log at its end.
  log.scrollTop = who === "kavach" && typeof content !== "string" ? item.offsetTop : log.scrollHeight;
  return item;
}

async function askAssistant(question) {
  const message = question.trim();
  if (!message || $("assistant-send").disabled) return;
  $("assistant-error").textContent = "";
  $("assistant-input").value = "";
  addAssistantLine("staff", message);
  const waiting = addAssistantLine("kavach", "Looking it up…");
  waiting.classList.add("is-waiting");
  for (const b of document.querySelectorAll("#assistant button[data-ask], #assistant-send")) b.disabled = true;
  try {
    const answer = await api("/api/staff/assistant", {
      method: "POST",
      body: JSON.stringify({ message, session_id: assistantSession }),
    });
    assistantSession = answer.session_id;
    waiting.remove();
    addAssistantLine("kavach", renderAnswer(answer.reply));
  } catch (error) {
    waiting.remove();
    $("assistant-error").textContent = error.message;
  } finally {
    for (const b of document.querySelectorAll("#assistant button[data-ask], #assistant-send")) b.disabled = false;
    $("assistant-input").focus();
  }
}

async function init() {
  $("login-form").addEventListener("submit", login);
  $("logout").addEventListener("click", logout);
  $("hold-button").addEventListener("click", (e) => runAction(e.currentTarget, "hold"));
  $("ack-button").addEventListener("click", (e) => runAction(e.currentTarget, "ack_clear"));
  $("alert-contact").addEventListener("click", (e) => protectAction(e.currentTarget, "alert-contact"));
  $("packet-contact").addEventListener("click", (e) =>
    protectAction(e.currentTarget, "packet/send", { to: "contact" }),
  );
  $("packet-customer").addEventListener("click", (e) =>
    protectAction(e.currentTarget, "packet/send", { to: "customer" }),
  );
  $("release-button").addEventListener("click", (e) => {
    const reason = $("release-reason").value.trim();
    // The server enforces this too; checking here just explains it before anything is sent.
    if ((reason.match(/[\p{L}\p{N}]/gu) || []).length < 10) {
      $("case-error").textContent = "Write a reason with at least 10 letters or digits before releasing.";
      $("release-reason").focus();
      return;
    }
    runAction(e.currentTarget, "release", { reason });
  });
  $("assistant-open").addEventListener("click", () =>
    toggleAssistant($("assistant").classList.contains("hidden")),
  );
  $("assistant-close").addEventListener("click", () => toggleAssistant(false));
  // The panel opens just below the staff bar, whose height changes as it wraps.
  const topbar = document.querySelector("#screen-console .topbar");
  new ResizeObserver(() =>
    document.documentElement.style.setProperty("--topbar-h", `${topbar.offsetHeight}px`),
  ).observe(topbar);
  $("assistant").addEventListener("keydown", (e) => {
    if (e.key === "Escape") toggleAssistant(false);
  });
  $("assistant-form").addEventListener("submit", (e) => {
    e.preventDefault();
    askAssistant($("assistant-input").value);
  });
  for (const button of document.querySelectorAll("#assistant [data-ask]")) {
    button.addEventListener("click", () => askAssistant(button.dataset.ask));
  }
  $("counter-start").addEventListener("click", startCounterCheck);
  $("counter-stop").addEventListener("click", () => counterCall?.hangUp());
  $("counter-on-call").addEventListener("change", markOnCall);
  for (const button of document.querySelectorAll("[data-filter]")) {
    button.addEventListener("click", () => {
      queueFilter = button.dataset.filter;
      for (const b of document.querySelectorAll("[data-filter]")) {
        b.setAttribute("aria-pressed", String(b === button));
      }
      refreshQueue();
    });
  }
  const config = await fetch("/api/config").then((r) => r.json()).catch(() => ({}));
  $("demo-hint").classList.toggle("hidden", !config.demo_mode);
  const { staff } = await api("/api/staff/session").catch(() => ({ staff: null }));
  if (staff) signedIn(staff);
  else signedOut();
}

init();
