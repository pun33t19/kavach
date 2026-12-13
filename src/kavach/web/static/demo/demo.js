const $ = (id) => document.getElementById(id);
let signedIn = true;
// Messages already shown, so only a message that just arrived rises in.
const seen = { sms: new Set(), alerts: new Set() };
const primed = { sms: false, alerts: false };
function markNew(li, kind, key) {
  if (primed[kind] && !seen[kind].has(key)) li.classList.add("is-new");
  seen[kind].add(key);
}

async function call(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401) {
    signedIn = false;
    $("signin-needed").classList.remove("hidden");
  }
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}

async function refreshSms() {
  if (!signedIn) return;
  let messages;
  try {
    messages = await call("/api/demo/sms");
  } catch {
    return;
  }
  const list = $("sms");
  list.replaceChildren();
  $("sms-empty").classList.toggle("hidden", messages.length > 0);
  for (const m of messages) {
    const li = document.createElement("li");
    const meta = document.createElement("div");
    meta.className = "meta";
    const when = new Date(m.sent_at).toLocaleTimeString("en-IN", { timeStyle: "short" });
    meta.textContent = `To ${m.customer_name} (${m.to_phone}), ${when}`;
    const body = document.createElement("div");
    body.textContent = m.body;
    li.append(meta, body);
    markNew(li, "sms", `${m.sent_at}|${m.body}`);
    list.append(li);
  }
  primed.sms = true;
}

async function refreshAlerts() {
  if (!signedIn) return;
  let data;
  try {
    data = await call("/api/demo/alerts");
  } catch {
    return;
  }
  const live = {
    meta: "WhatsApp (Meta test number)", twilio: "WhatsApp (Twilio sandbox)",
    twilio_sms: "SMS (Twilio)", email: "email",
  };
  $("whatsapp-mode").textContent = data.providers.length
    ? `Live for people who joined as themselves: ${data.providers.map((p) => live[p] || p).join(", ")}. Synthetic customers' messages stay in the demo outbox.`
    : "Demo outbox: no live channel is configured, so messages are shown here instead of sent.";
  const list = $("alerts");
  list.replaceChildren();
  $("alerts-empty").classList.toggle("hidden", data.alerts.length > 0);
  for (const a of data.alerts) {
    const li = document.createElement("li");
    const meta = document.createElement("div");
    meta.className = "meta";
    const when = new Date(a.created_at).toLocaleTimeString("en-IN", { timeStyle: "short" });
    const via = live[a.provider] || "demo outbox";
    meta.textContent = `${a.kind.replaceAll("_", " ")} to ${a.to_masked} via ${via}: ${a.status}, ${when}`;
    const body = document.createElement("div");
    body.textContent = a.body;
    li.append(meta, body);
    if (a.error) {
      const err = document.createElement("div");
      err.className = "error";
      err.textContent = a.error;
      li.append(err);
    }
    markNew(li, "alerts", `${a.created_at}|${a.kind}|${a.to_masked}`);
    list.append(li);
  }
  primed.alerts = true;
}

async function loadCustomers() {
  const customers = await call("/api/customers");
  for (const c of customers) {
    const option = document.createElement("option");
    option.value = c.id;
    option.textContent = `${c.name} (${c.language})`;
    $("call-customer").append(option);
    $("upi-customer").append(option.cloneNode(true));
    $("branch-customer").append(option.cloneNode(true));
  }
}

async function seedUpi(pattern) {
  $("upi-status").textContent = "";
  try {
    const r = await call("/api/demo/upi-history", {
      method: "POST",
      body: JSON.stringify({ customer_id: $("upi-customer").value, pattern }),
    });
    $("upi-status").textContent = pattern === "max_size"
      ? `Added ${r.payments} payments of ₹95,000 (to ${r.upi_id}). A third ₹90,000+ UPI payment by a customer aged 60+ now trips the rule.`
      : `Added ${r.payments} payments of ₹5,000 to ${r.upi_id}. A third payment to it within 10 minutes now trips the rule.`;
  } catch (error) {
    $("upi-status").textContent = error.message;
  }
}
$("branch-fd").addEventListener("click", async () => {
  $("branch-status").textContent = "";
  try {
    const id = $("branch-customer").value;
    const customer = await call(`/api/customers/${encodeURIComponent(id)}`);
    const fd = customer.fds.find((f) => f.status === "active");
    if (!fd) throw new Error("This customer has no active FD left. Reset the demo data.");
    const t = await call("/api/transfers", {
      method: "POST",
      body: JSON.stringify({ customer_id: id, entry_point: "branch", kind: "fd_closure", fd_id: fd.id }),
    });
    $("branch-status").textContent = t.state === "cooling_off"
      ? "Flagged at the counter. Open the case in the staff console and start the Kavach check."
      : `Not flagged (${t.state}).`;
  } catch (error) {
    $("branch-status").textContent = error.message;
  }
});
$("seed-max-size").addEventListener("click", () => seedUpi("max_size"));
$("seed-rapid").addEventListener("click", () => seedUpi("rapid_repeat"));

$("call-now").addEventListener("click", async () => {
  $("call-status").textContent = "";
  try {
    const result = await call("/api/demo/call", {
      method: "POST",
      body: JSON.stringify({ customer_id: $("call-customer").value }),
    });
    $("call-status").textContent = result.devices_with_alerts
      ? `Ringing: push delivered to ${result.delivered} of ${result.devices_with_alerts} phone(s) with alerts on.`
      : "Ringing: no phone with alerts on, so the call shows as a banner in the open app.";
  } catch (error) {
    $("call-status").textContent = error.message;
  }
});

$("reset").addEventListener("click", async () => {
  try {
    await call("/api/demo/reset", { method: "POST" });
    $("status").textContent = "Demo data reset.";
    refreshSms();
  } catch (error) {
    $("status").textContent = error.message;
  }
});

$("clear-devices").addEventListener("click", async () => {
  try {
    const result = await call("/api/demo/devices", { method: "DELETE" });
    $("status").textContent = `Removed ${result.removed} registered phone(s).`;
  } catch (error) {
    $("status").textContent = error.message;
  }
});

fetch("/api/staff/session")
  .then((r) => r.json())
  .then(({ staff }) => {
    $("me").textContent = staff ? `Signed in as ${staff.name}` : "Not signed in";
    $("signin-hint").classList.toggle("hidden", Boolean(staff));
  })
  .catch(() => {});
loadCustomers();
refreshSms();
refreshAlerts();
setInterval(refreshSms, 3000);
setInterval(refreshAlerts, 5000);
