// Staff console (fraud-ops / manager / teller). Every hold or release is two calls: mint a
// single-use confirmation token for this case and action, then send it to the hold executor.
import { rupees } from "/shared/i18n.js";

const $ = (id) => document.getElementById(id);
let me = null;
let selectedCaseId = null;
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
const CHANNEL_LABELS = { voice: "voice call", tap: "tap answers", pause_answer: "pause screen" };
const ACTION_LABELS = {
  case_opened: "Case opened",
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
  lastQueue = "";
  clearInterval(pollTimer);
  $("login-error").textContent = message;
  showScreen("login");
}

function signedIn(staff) {
  me = staff;
  $("me").textContent = `${staff.name} · ${ROLE_LABELS[staff.role] || staff.role} · ${staff.branch}`;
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
  // Re-render only when something changed, so a click is never lost to a rebuild mid-press.
  const snapshot = JSON.stringify([cases, selectedCaseId]);
  if (snapshot === lastQueue) return;
  lastQueue = snapshot;
  const list = $("queue");
  list.replaceChildren();
  $("queue-empty").classList.toggle("hidden", cases.length > 0);
  for (const c of cases) {
    const item = document.createElement("li");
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
    detail.textContent = `${KIND_LABELS[c.kind] || c.kind} · ${rupees(c.amount)}`;
    button.append(top, detail);
    button.addEventListener("click", () => openCase(c.id));
    item.append(button);
    list.append(item);
  }
}

async function openCase(caseId) {
  selectedCaseId = caseId;
  $("case-error").textContent = "";
  $("release-reason").value = "";
  try {
    renderCase(await api(`/api/staff/cases/${encodeURIComponent(caseId)}`));
  } catch (error) {
    $("case-error").textContent = error.message;
  }
  refreshQueue();
}

function renderCase(c) {
  const t = c.transfer;
  $("case-placeholder").classList.add("hidden");
  $("case").classList.remove("hidden");
  $("case-title").textContent = `Case ${c.id}`;
  $("case-state").className = `badge ${c.state}`;
  $("case-state").textContent = STATE_LABELS[c.state] || c.state;
  $("case-customer").textContent =
    `${c.customer.name}, ${c.customer.age} · language: ${c.customer.language}`;
  $("case-transfer").textContent =
    `${KIND_LABELS[t.kind] || t.kind} via ${t.entry_point} · ${t.state.replaceAll("_", " ")}`;
  $("case-amount").textContent = rupees(t.amount);
  const UPI_STATE = {
    review: " · UPI ID under review: payments to it are stopped",
    blocked: " · UPI ID blocked by staff",
    verified: " · UPI ID verified: the customer can pay it again",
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
    let text = `${when} · ${ACTION_LABELS[a.action] || a.action} by ${who}`;
    if (a.detail && a.detail.reason) text += ` · reason: "${a.detail.reason}"`;
    li.textContent = text;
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
    if (a.error) li.append(` · ${a.error}`);
    list.append(li);
  }
}

const VIA = {
  outbox: "demo outbox", meta: "WhatsApp", twilio: "WhatsApp", twilio_sms: "SMS", email: "email",
};

async function protectAction(button, path, body) {
  $("case-error").textContent = "";
  button.disabled = true;
  try {
    await api(`/api/staff/cases/${encodeURIComponent(selectedCaseId)}/${path}`, {
      method: "POST",
      body: JSON.stringify(body || {}),
    });
    renderCase(await api(`/api/staff/cases/${encodeURIComponent(selectedCaseId)}`));
  } catch (error) {
    $("case-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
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
    ` · ${level}${a && a.emotion_cue ? ` · emotion: ${a.emotion_cue}` : ""}`;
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
      link.textContent = adv ? `${adv.issuer}, ${adv.date}` : id;
      if (adv) {
        link.href = adv.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.title = adv.title;
      }
      if (i) cites.append(" · ");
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
  // Mint a token bound to this case, this action and this staff member, then use it once.
  const { token } = await api(`/api/staff/cases/${encodeURIComponent(selectedCaseId)}/tokens`, {
    method: "POST",
    body: JSON.stringify({ action }),
  });
  const path = action.replaceAll("_", "-"); // ack_clear -> /ack-clear
  return api(`/api/staff/cases/${encodeURIComponent(selectedCaseId)}/${path}`, {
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
    if (reason.length < 10) {
      $("case-error").textContent = "Write a reason of at least 10 characters before releasing.";
      $("release-reason").focus();
      return;
    }
    runAction(e.currentTarget, "release", { reason });
  });
  const config = await fetch("/api/config").then((r) => r.json()).catch(() => ({}));
  $("demo-hint").classList.toggle("hidden", !config.demo_mode);
  const { staff } = await api("/api/staff/session").catch(() => ({ staff: null }));
  if (staff) signedIn(staff);
  else signedOut();
}

init();
