const $ = (id) => document.getElementById(id);
const LABELS = {
  name: "Name", age: "Age", mobile: "Mobile (masked)", language: "Language",
  reported_by_bank_at: "Flagged by the bank at", entry_point: "Channel",
  description: "What happened", reference: "Bank reference", kind: "Type", amount: "Amount",
  status: "Status", flagged_because: "Why the bank paused it", payee_name: "Payee name",
  payee_account_or_upi: "Account / IFSC or UPI ID", payee_added_at: "Payee added on",
};

function fill(id, data) {
  const dl = $(id);
  for (const [key, value] of Object.entries(data)) {
    const dt = document.createElement("dt");
    dt.textContent = LABELS[key] || key;
    const dd = document.createElement("dd");
    const isTime = key.endsWith("_at") && value;
    dd.textContent = Array.isArray(value)
      ? value.join("; ")
      : isTime
        ? new Date(value).toLocaleString("en-IN")
        : value ?? "–";
    dl.append(dt, dd);
  }
}

async function load() {
  const caseId = new URLSearchParams(location.search).get("case");
  const response = await fetch(`/api/staff/cases/${encodeURIComponent(caseId || "")}/packet`);
  if (!response.ok) {
    $("error").textContent = response.status === 401
      ? "Sign in on the staff console first." : "Could not load this case.";
    return;
  }
  const p = await response.json();
  $("case-id").textContent = p.case_id;
  $("category").textContent = p.category;
  fill("complainant", p.complainant);
  fill("incident", p.incident);
  fill("transaction", p.transaction);
  fill("suspect", p.suspect);
  const advisories = Object.fromEntries((p.evidence.advisories || []).map((a) => [a.id, a]));
  for (const s of p.evidence.signals) {
    const li = document.createElement("li");
    const cites = s.advisory_ids.map((id) => advisories[id]?.title || id).join("; ");
    li.textContent = `${s.type.replaceAll("_", " ")}: "${s.evidence}" (public advisory: ${cites})`;
    $("evidence").append(li);
  }
  if (!p.evidence.signals.length) $("evidence").append("No voice-check signals recorded.");
  for (const e of p.timeline) {
    const li = document.createElement("li");
    li.textContent = `${new Date(e.at).toLocaleString("en-IN")}: ${e.action.replaceAll("_", " ")} by ${e.by}`;
    $("timeline").append(li);
  }
}

$("print").addEventListener("click", () => window.print());
load();
