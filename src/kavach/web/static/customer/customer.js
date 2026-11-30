// Customer bank app (demo). Talks only to the customer endpoints of the mock core banking API.
import { PAUSE_COPY, rupees } from "/shared/i18n.js";

const $ = (id) => document.getElementById(id);
const screens = ["home", "paused", "waiting", "done"];
let customer = null;
let currentTransfer = null;

function show(name) {
  for (const s of screens) $(`screen-${s}`).classList.toggle("hidden", s !== name);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}

async function loadCustomer(id) {
  customer = await api(`/api/customers/${id}`);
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
      button.textContent = "Close FD early";
      button.addEventListener("click", () => closeFd(fd.id));
      li.append(button);
    }
    fdList.append(li);
  }

  const payeeSelect = $("send-payee");
  payeeSelect.replaceChildren();
  for (const p of customer.payees) {
    const option = document.createElement("option");
    option.value = p.id;
    const added = new Date(p.added_at);
    const isNew = Date.now() - added.getTime() < 24 * 3600 * 1000;
    option.textContent = `${p.name} · ${p.identifier}${p.kind === "upi" ? " (UPI)" : ""}${isNew ? " · added today" : ""}`;
    option.dataset.kind = p.kind;
    payeeSelect.append(option);
  }
  $("home-error").textContent = "";
}

async function submitTransfer(body) {
  $("home-error").textContent = "";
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
    $("home-error").textContent = error.message;
  }
}

function closeFd(fdId) {
  const payeeId = $("send-payee").value;
  const kind = $("send-payee").selectedOptions[0]?.dataset.kind;
  // Scam pattern: break the FD and send the proceeds to a payee. Proceeds go to the selected
  // bank payee; for a UPI payee, they stay in savings.
  submitTransfer({
    entry_point: "app",
    kind: "fd_closure",
    fd_id: fdId,
    payee_id: kind === "bank" ? payeeId : null,
  });
}

function sendMoney() {
  const option = $("send-payee").selectedOptions[0];
  const isUpi = option?.dataset.kind === "upi";
  submitTransfer({
    entry_point: isUpi ? "upi" : "app",
    kind: isUpi ? "upi" : "bank_transfer",
    payee_id: option?.value,
    amount: Number($("send-amount").value),
  });
}

function showPaused(transfer) {
  const copy = PAUSE_COPY[customer.language] || PAUSE_COPY.hinglish;
  const payee = customer.payees.find((p) => p.id === transfer.payee_id);
  $("paused-amount").textContent = rupees(transfer.amount);
  $("paused-to").textContent = payee
    ? `to ${payee.name} (${payee.identifier})`
    : "FD closure";
  $("paused-question").textContent = copy.question;
  $("answer-yes").textContent = `${copy.yes} / Yes`;
  $("answer-no").textContent = `${copy.no} / No`;
  $("paused-officers").textContent = copy.officers;
  $("callback-number").textContent = transfer.callback_number;
  for (const el of document.querySelectorAll(".callback-number")) {
    el.textContent = transfer.callback_number;
  }
  show("paused");
}

async function answer(value) {
  await api(`/api/transfers/${currentTransfer.id}/pause-answer`, {
    method: "POST",
    body: JSON.stringify({ answer: value }),
  });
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
    $("home-error").textContent = error.message;
  }
}

async function init() {
  const customers = await api("/api/customers");
  const picker = $("customer-picker");
  for (const c of customers) {
    const option = document.createElement("option");
    option.value = c.id;
    option.textContent = `${c.name} (${c.age}, ${c.language})`;
    picker.append(option);
  }
  const fromUrl = new URLSearchParams(location.search).get("customer");
  if (fromUrl) picker.value = fromUrl;
  picker.addEventListener("change", () => {
    loadCustomer(picker.value);
    show("home");
  });
  $("send-button").addEventListener("click", sendMoney);
  $("payee-button").addEventListener("click", addPayee);
  $("answer-yes").addEventListener("click", () => answer("yes"));
  $("answer-no").addEventListener("click", () => answer("no"));
  for (const id of ["back-home-1", "back-home-2"]) $(id).addEventListener("click", () => show("home"));
  await loadCustomer(picker.value);
}

init();
