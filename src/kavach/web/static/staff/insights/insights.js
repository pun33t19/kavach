// Insights: the morning digest, then every chart for the chosen grouping (weeks, months or
// years). The server counts everything (kavach.bank.insights); this file only draws it.
// Every chart has a table view, and every value a tooltip shows is also in that table.
import { rupees } from "/shared/i18n.js";

const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const EASE = "cubic-bezier(0.16, 1, 0.3, 1)"; // --ease-out
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

const OUTCOMES = [
  ["protected", "Scam stopped"],
  ["held", "Money on hold"],
  ["released", "Released after a hold"],
  ["cleared", "Cleared by Kavach"],
  ["open", "Still open"],
];
const ENTRY_POINTS = [
  ["app", "Mobile app"],
  ["upi", "UPI"],
  ["branch", "Branch counter"],
];
const CHANNELS = [
  ["voice", "Voice call"],
  ["tap", "Tapped answers"],
  ["branch", "Counter check"],
];
const FULL_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const WORD = { weeks: "week", months: "month", years: "year" };
const ROLE_LABELS = { teller: "Teller", branch_manager: "Branch manager", fraud_ops: "Fraud-ops officer" };

// One square per state, at (column, row), placed roughly where the state lies.
const TILES = [
  ["JK", 2, 0], ["LA", 3, 0],
  ["PB", 2, 1], ["HP", 3, 1], ["AR", 7, 1],
  ["RJ", 1, 2], ["HR", 2, 2], ["DL", 3, 2], ["UK", 4, 2], ["SK", 6, 2], ["AS", 7, 2],
  ["GJ", 1, 3], ["MP", 2, 3], ["UP", 3, 3], ["BR", 4, 3], ["WB", 5, 3], ["ML", 6, 3], ["NL", 7, 3],
  ["MH", 2, 4], ["CT", 3, 4], ["JH", 4, 4], ["OD", 5, 4], ["TR", 6, 4], ["MN", 7, 4],
  ["GA", 1, 5], ["KA", 2, 5], ["TS", 3, 5], ["AP", 4, 5], ["MZ", 7, 5],
  ["KL", 2, 6], ["TN", 3, 6],
]; // prettier-ignore
const STATE_NAMES = {
  JK: "Jammu and Kashmir", LA: "Ladakh", PB: "Punjab", HP: "Himachal Pradesh", UK: "Uttarakhand",
  RJ: "Rajasthan", HR: "Haryana", DL: "Delhi", UP: "Uttar Pradesh", BR: "Bihar", SK: "Sikkim",
  AS: "Assam", AR: "Arunachal Pradesh", GJ: "Gujarat", MP: "Madhya Pradesh", CT: "Chhattisgarh",
  JH: "Jharkhand", WB: "West Bengal", ML: "Meghalaya", NL: "Nagaland", MH: "Maharashtra",
  TS: "Telangana", OD: "Odisha", TR: "Tripura", MZ: "Mizoram", MN: "Manipur", GA: "Goa",
  KA: "Karnataka", AP: "Andhra Pradesh", KL: "Kerala", TN: "Tamil Nadu",
}; // prettier-ignore

let period = "weeks";
let rankBy = "branches";
let data = null;
let loadSeq = 0;
const tablesOpen = new Set(); // cards showing their table instead of the chart

// --- formatting ---------------------------------------------------------------------------------

const count = (v) => Number(v).toLocaleString("en-IN");
function short(x) {
  return x >= 100 ? String(Math.round(x)) : x.toFixed(x >= 10 ? 1 : 2).replace(/\.?0+$/, "");
}
function money(v) {
  // Indian units: crore (1,00,00,000) and lakh (1,00,000).
  if (v >= 1e7) return `₹${short(v / 1e7)} Cr`;
  if (v >= 1e5) return `₹${short(v / 1e5)} L`;
  return rupees(Math.round(v));
}
const percent = (v) => `${Math.round(v * 100)}%`;
// A share of a whole, where a sliver reads "<1%" rather than a misleading "0%".
const share = (v, total) => (!total ? "0%" : v > 0 && v / total < 0.005 ? "<1%" : percent(v / total));
const KPI_FORMAT = {
  money_protected: money,
  scams_stopped: count,
  flagged: count,
  genuine_cleared: count,
  false_alarm_rate: percent,
  median_decision_minutes: (v) => `${v} min`,
};
function longDate(iso, withDay = false) {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-IN", {
    timeZone: "UTC",
    weekday: withDay ? "long" : undefined,
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

// --- DOM helpers --------------------------------------------------------------------------------

function svgEl(tag, attrs = {}, parent = null) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    // Through the style object, not the attribute: the page's CSP refuses style attributes.
    if (key === "style") node.style.cssText = value;
    else node.setAttribute(key, value);
  }
  parent?.append(node);
  return node;
}
function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else if (key === "style") node.style.cssText = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}
const colour = (key) => `var(--chart-${key})`;
function animate(node, frames, options) {
  if (reduceMotion.matches || !node.animate) return;
  node.animate(frames, { duration: 420, easing: EASE, fill: "backwards", ...options });
}

// --- tooltip ------------------------------------------------------------------------------------

const tip = $("tip");
function showTip(content, x, y) {
  const { title, rows } = content();
  tip.replaceChildren(h("p", { class: "tip-title", text: title }));
  for (const row of rows) {
    tip.append(
      h(
        "p",
        { class: "tip-row" },
        h("span", { class: "tip-key", style: row.key ? `--c: ${colour(row.key)}` : "" }),
        h("strong", { text: row.value }),
        h("span", { text: row.label }),
      ),
    );
  }
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  const left = Math.min(x + 14, innerWidth - box.width - 8);
  const top = y + 14 + box.height > innerHeight ? y - box.height - 14 : y + 14;
  tip.style.transform = `translate(${Math.max(8, left)}px, ${Math.max(8, top)}px)`;
}
function hideTip() {
  tip.hidden = true;
}
// Pointer and keyboard get the same readout; `mark` is the element that lifts while it shows.
function hover(target, content, mark = target, frame = target.closest("svg, ol, ul, table")) {
  const on = (x, y) => {
    frame?.classList.add("hovering");
    mark.classList.add("on");
    showTip(content, x, y);
  };
  const off = () => {
    frame?.classList.remove("hovering");
    mark.classList.remove("on");
    hideTip();
  };
  target.addEventListener("pointermove", (e) => on(e.clientX, e.clientY));
  target.addEventListener("pointerdown", (e) => on(e.clientX, e.clientY));
  target.addEventListener("pointerleave", off);
  target.addEventListener("focus", () => {
    const r = target.getBoundingClientRect();
    on(r.left + r.width / 2, r.top + Math.min(r.height, 24));
  });
  target.addEventListener("blur", off);
}

// --- scales -------------------------------------------------------------------------------------

function ticks(max, howMany = 4, whole = true) {
  const raw = Math.max(max, 1) / howMany;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / magnitude;
  let step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * magnitude;
  if (whole) step = Math.max(1, Math.round(step));
  const top = Math.ceil(Math.max(max, 1) / step) * step;
  return Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);
}
function bucket(value, max, steps = 6) {
  return value <= 0 ? 0 : Math.min(steps, Math.max(1, Math.ceil((value / max) * steps)));
}
const seq = (n) => (n === 0 ? "var(--chart-empty)" : `var(--chart-seq-${n})`);

// A frame with a y axis and gridlines; returns what the chart needs to place its marks.
function axisFrame(plot, label, max, format, height = 240) {
  const width = Math.max(plot.clientWidth, 280);
  const m = { t: 12, r: 8, b: 28, l: 52 };
  const ys = ticks(max, 4, format === count);
  const top = ys.at(-1);
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "group", "aria-label": label });
  const ih = height - m.t - m.b;
  const y = (v) => m.t + ih - (v / top) * ih;
  for (const v of ys) {
    svgEl("line", { x1: m.l, x2: width - m.r, y1: y(v), y2: y(v), class: v ? "gridline" : "baseline" }, svg);
    svgEl("text", { x: m.l - 8, y: y(v), class: "tick", "text-anchor": "end", "dominant-baseline": "middle" }, svg)
      .textContent = format(v);
  }
  plot.replaceChildren(svg);
  return { svg, m, width, height, ih, iw: width - m.l - m.r, y, base: m.t + ih };
}
function xLabels(f, labels, band) {
  const every = Math.ceil(52 / band); // keep about 52px between labels
  labels.forEach((text, i) => {
    if ((labels.length - 1 - i) % every) return; // always label the latest bucket
    svgEl("text", { x: f.m.l + band * i + band / 2, y: f.height - 8, class: "tick", "text-anchor": "middle" }, f.svg)
      .textContent = text;
  });
}

// --- legend and table view ----------------------------------------------------------------------

function legend(list, items, total = null) {
  list.replaceChildren(
    ...items.map(([key, label, value]) =>
      h(
        "li",
        {},
        h("span", { class: "sw", style: `--c: ${colour(key)}` }),
        h("span", { text: label }),
        total === null ? null : h("span", { class: "num", text: count(value) }),
        total === null ? null : h("span", { class: "num muted", text: share(value, total) }),
      ),
    ),
  );
}
function table(card, caption, head, rows) {
  const view = card.querySelector(".table-view");
  view.replaceChildren(
    h(
      "table",
      {},
      h("caption", { class: "muted small", text: caption }),
      h("thead", {}, h("tr", {}, ...head.map((text, i) => h("th", { scope: "col", class: i ? "num" : "", text })))),
      h("tbody", {}, ...rows.map((row) => h("tr", {}, ...row.map((text, i) => h(i ? "td" : "th", i ? { class: "num", text } : { scope: "row", text }))))),
    ),
  );
}
function syncTable(card) {
  const open = tablesOpen.has(card.id);
  const button = card.querySelector("[data-table]");
  button.textContent = open ? "Show chart" : "Show table";
  button.setAttribute("aria-expanded", String(open));
  card.querySelector(".table-view").hidden = !open;
  for (const part of card.querySelectorAll(".plot, .legend, .scale")) part.hidden = open;
}

// --- charts -------------------------------------------------------------------------------------

function drawOutcomes(card, series, animated) {
  const word = WORD[period];
  $("t-outcomes").textContent = `Outcomes by ${word}`;
  const present = OUTCOMES.filter(([key]) => series.some((s) => s[key] > 0));
  legend(card.querySelector(".legend"), present);
  const f = axisFrame(
    card.querySelector(".plot"),
    `Cases by ${word}, split by outcome`,
    Math.max(...series.map((s) => s.flagged)),
    count,
  );
  const band = f.iw / series.length;
  const barWidth = Math.min(24, band * 0.62);
  const columns = svgEl("g", {}, f.svg);
  series.forEach((s, i) => {
    const x = f.m.l + band * i + (band - barWidth) / 2;
    const column = svgEl("g", { class: "mark" }, columns);
    const parts = present.filter(([key]) => s[key] > 0);
    let bottom = f.base;
    parts.forEach(([key], j) => {
      const height = f.base - f.y(s[key]);
      const gap = j ? 2 : 0; // a 2px surface gap between stacked segments
      const h2 = Math.max(0, height - gap);
      const yTop = bottom - height;
      const radius = j === parts.length - 1 ? Math.min(4, h2, barWidth / 2) : 0;
      svgEl("path", { d: roundedTop(x, yTop, barWidth, h2, radius), style: `fill: ${colour(key)}` }, column);
      bottom = yTop;
    });
    if (animated) {
      column.style.transformOrigin = `0 ${f.base}px`;
      animate(column, [{ transform: "scaleY(0)" }, { transform: "scaleY(1)" }], { delay: i * 30 });
    }
    const hit = svgEl("rect", { x: f.m.l + band * i, y: f.m.t, width: band, height: f.ih, class: "hit", tabindex: 0, role: "img" }, f.svg);
    hit.setAttribute("aria-label", `${s.label}: ${s.flagged} cases. ${parts.map(([k, l]) => `${l} ${s[k]}`).join(", ")}`);
    hover(hit, () => ({
      title: `${s.label}: ${count(s.flagged)} cases`,
      rows: parts.map(([key, label]) => ({ key, value: count(s[key]), label })),
    }), column);
  });
  xLabels(f, series.map((s) => s.label), band);
  table(card, `Cases by ${word}`, [word[0].toUpperCase() + word.slice(1), ...OUTCOMES.map(([, l]) => l), "All cases"],
    series.map((s) => [s.label, ...OUTCOMES.map(([k]) => count(s[k])), count(s.flagged)]));
}

// A bar with only its data end (the top) rounded.
function roundedTop(x, y, w, h, r) {
  if (h <= 0) return "";
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function drawMoney(card, series, animated) {
  const word = WORD[period];
  $("t-money").textContent = `Money protected by ${word}`;
  const f = axisFrame(
    card.querySelector(".plot"),
    `Money protected by ${word}`,
    Math.max(...series.map((s) => s.money_protected)),
    money,
  );
  const band = f.iw / series.length;
  const points = series.map((s, i) => [f.m.l + band * i + band / 2, f.y(s.money_protected)]);
  const line = points.map(([x, y], i) => `${i ? "L" : "M"}${x},${y}`).join("");
  const area = svgEl("path", { d: `${line}L${points.at(-1)[0]},${f.base}L${points[0][0]},${f.base}Z`, class: "area" }, f.svg);
  const stroke = svgEl("path", { d: line, class: "line", pathLength: 1 }, f.svg);
  // Direct label on the latest value only.
  const [lx, ly] = points.at(-1);
  // Above every point it spans, so the line never runs through it.
  const above = Math.min(...points.filter(([x]) => x >= lx - 64 - band).map(([, y]) => y)) - 10;
  const last = svgEl("text", { x: lx, y: Math.max(above, 4), class: "value-label", "text-anchor": "end" }, f.svg);
  last.textContent = money(series.at(-1).money_protected);
  const cross = svgEl("line", { y1: f.m.t, y2: f.base, class: "crosshair", visibility: "hidden" }, f.svg);
  const dot = svgEl("circle", { r: 4, class: "dot", visibility: "hidden" }, f.svg);
  series.forEach((s, i) => {
    const hit = svgEl("rect", { x: f.m.l + band * i, y: f.m.t, width: band, height: f.ih, class: "hit", tabindex: 0, role: "img" }, f.svg);
    hit.setAttribute("aria-label", `${s.label}: ${rupees(s.money_protected)} protected, ${s.scams_stopped} scams stopped`);
    const show = () => {
      const [x, y] = points[i];
      for (const n of [cross]) { n.setAttribute("x1", x); n.setAttribute("x2", x); n.setAttribute("visibility", "visible"); }
      dot.setAttribute("cx", x); dot.setAttribute("cy", y); dot.setAttribute("visibility", "visible");
    };
    const hideMarks = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); };
    hit.addEventListener("pointerenter", show);
    hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", hideMarks);
    hit.addEventListener("blur", hideMarks);
    hover(hit, () => ({
      title: s.label,
      rows: [
        { key: "protected", value: rupees(s.money_protected), label: "protected" },
        { value: count(s.scams_stopped), label: "scams stopped" },
      ],
    }), hit, null);
  });
  xLabels(f, series.map((s) => s.label), band);
  if (animated) {
    animate(stroke, [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], { duration: 900 });
    animate(area, [{ opacity: 0 }, { opacity: 1 }], { duration: 500, delay: 400 });
    animate(last, [{ opacity: 0 }, { opacity: 1 }], { duration: 220, delay: 800 });
  }
  table(card, `Money protected by ${word}`, [word[0].toUpperCase() + word.slice(1), "Money protected", "Scams stopped"],
    series.map((s) => [s.label, rupees(s.money_protected), count(s.scams_stopped)]));
}

function drawDonut(card, items, centreLabel, animated) {
  const parts = items.filter(([, , v]) => v > 0);
  const total = parts.reduce((sum, [, , v]) => sum + v, 0);
  legend(card.querySelector(".legend"), parts, total);
  const size = 200, r = 76, width = 22, c = size / 2;
  const circumference = 2 * Math.PI * r;
  const svg = svgEl("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, role: "group", "aria-label": `${centreLabel}: ${total}` });
  const mask = svgEl("mask", { id: `sweep-${card.id}` }, svgEl("defs", {}, svg));
  const sweep = svgEl("circle", { cx: c, cy: c, r, fill: "none", stroke: "white", "stroke-width": width + 6, "stroke-dasharray": circumference, transform: `rotate(-90 ${c} ${c})` }, mask);
  const ring = svgEl("g", { mask: `url(#sweep-${card.id})` }, svg);
  let offset = 0;
  for (const [key, label, value] of parts) {
    const length = (value / total) * circumference;
    const gap = parts.length > 1 ? 2 : 0;
    const arc = svgEl("circle", {
      cx: c, cy: c, r, fill: "none", class: "arc", tabindex: 0, role: "img",
      "stroke-width": width,
      "stroke-dasharray": `${Math.max(length - gap, 0.5)} ${circumference}`,
      "stroke-dashoffset": -offset,
      transform: `rotate(-90 ${c} ${c})`,
      style: `stroke: ${colour(key)}`,
    }, ring); // prettier-ignore
    arc.setAttribute("aria-label", `${label}: ${value}, ${share(value, total)}`);
    hover(arc, () => ({ title: label, rows: [{ key, value: count(value), label: `${share(value, total)} of ${count(total)}` }] }));
    offset += length;
  }
  svgEl("text", { x: c, y: c - 4, class: "donut-total", "text-anchor": "middle" }, svg).textContent = count(total);
  svgEl("text", { x: c, y: c + 18, class: "tick", "text-anchor": "middle" }, svg).textContent = centreLabel;
  card.querySelector(".plot").replaceChildren(svg);
  if (animated) animate(sweep, [{ strokeDashoffset: circumference }, { strokeDashoffset: 0 }], { duration: 800 });
  table(card, centreLabel, ["", "Cases", "Share"], parts.map(([, label, v]) => [label, count(v), percent(v / total)]));
}

function drawBars(card, items, caption, animated) {
  const max = Math.max(1, ...items.map((i) => i.value));
  const total = items.reduce((sum, i) => sum + i.value, 0);
  const list = h("ol", { class: "bars" });
  items.forEach((item, n) => {
    const fill = h("span", { class: "bar-fill", style: `width: ${(item.value / max) * 100}%` });
    const row = h(
      "li",
      { tabindex: 0, "aria-label": `${item.label}: ${item.value}` },
      h("span", { class: "bar-label", text: item.label }),
      h("span", { class: "bar-value", text: count(item.value) }),
      h("span", { class: "bar-track" }, fill),
    );
    hover(row, () => ({ title: item.label, rows: [{ key: "protected", value: count(item.value), label: `${percent(item.value / (total || 1))} of ${count(total)}` }] }), row, list);
    if (animated) animate(fill, [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { delay: 80 + n * 40, duration: 600 });
    list.append(row);
  });
  card.querySelector(".plot").replaceChildren(list);
  table(card, caption, ["", "Cases", "Share"], items.map((i) => [i.label, count(i.value), percent(i.value / (total || 1))]));
}

function drawAges(card, ages, animated) {
  legend(card.querySelector(".legend"), [["protected", "Scam stopped"], ["cleared", "Genuine customer"]]);
  const max = Math.max(1, ...ages.map((a) => a.flagged));
  const list = h("ol", { class: "bars" });
  ages.forEach((a, n) => {
    const genuine = a.flagged - a.scams_stopped;
    const bar = h(
      "span",
      { class: "bar-stack", style: `width: ${(a.flagged / max) * 100}%` },
      h("span", { class: "seg", style: `flex: ${a.scams_stopped}; --c: ${colour("protected")}` }),
      genuine ? h("span", { class: "seg", style: `flex: ${genuine}; --c: ${colour("cleared")}` }) : null,
    );
    const share = a.flagged ? percent(a.scams_stopped / a.flagged) : "0%";
    const row = h(
      "li",
      { tabindex: 0, "aria-label": `Age ${a.band}: ${a.flagged} flagged, ${a.scams_stopped} were scams` },
      h("span", { class: "bar-label", text: a.band }),
      h("span", { class: "bar-value", text: `${share} scams` }),
      h("span", { class: "bar-track" }, bar),
    );
    hover(row, () => ({
      title: `Age ${a.band}: ${count(a.flagged)} flagged`,
      rows: [
        { key: "protected", value: count(a.scams_stopped), label: "scams stopped" },
        { key: "cleared", value: count(genuine), label: "genuine customers" },
      ],
    }), row, list);
    if (animated) animate(bar, [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { delay: 80 + n * 50, duration: 600 });
    list.append(row);
  });
  card.querySelector(".plot").replaceChildren(list);
  table(card, "Flagged customers by age", ["Age", "Flagged", "Scams stopped", "Share that were scams"],
    ages.map((a) => [a.band, count(a.flagged), count(a.scams_stopped), a.flagged ? percent(a.scams_stopped / a.flagged) : "0%"]));
}

function scale(card, max) {
  const steps = [1, 2, 3, 4, 5, 6].map((n) => h("span", { class: "sw sw-wide", style: `--c: ${seq(n)}` }));
  card.querySelector(".scale").replaceChildren(
    h("span", { text: "Fewer" }), ...steps, h("span", { text: `More (up to ${count(max)})` }),
  );
}

function drawHeatmap(card, heat, animated) {
  const plot = card.querySelector(".plot");
  const width = Math.max(plot.clientWidth, 280);
  const left = 40, bottom = 22;
  const cell = (width - left) / 24;
  const rowH = Math.min(28, Math.max(16, cell));
  const height = rowH * 7 + bottom;
  const max = Math.max(1, ...heat.counts.flat());
  let peak = [0, 0];
  heat.counts.forEach((row, d) => row.forEach((v, hr) => { if (v > heat.counts[peak[0]][peak[1]]) peak = [d, hr]; }));
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`, width, height, tabindex: 0, class: "heat",
    role: "img", "aria-label": `Flagged transfers by day and hour. Busiest: ${heat.days[peak[0]]} ${String(peak[1]).padStart(2, "0")}:00. Use the arrow keys to read each hour.`,
  }); // prettier-ignore
  const cells = [];
  heat.counts.forEach((row, d) => {
    svgEl("text", { x: 0, y: d * rowH + rowH / 2, class: "tick", "dominant-baseline": "middle" }, svg).textContent = heat.days[d];
    row.forEach((v, hr) => {
      const rect = svgEl("rect", {
        x: left + hr * cell, y: d * rowH, width: cell - 2, height: rowH - 2, rx: 3,
        style: `fill: ${seq(bucket(v, max))}`,
      }, svg); // prettier-ignore
      cells.push(rect);
      if (animated) animate(rect, [{ opacity: 0 }, { opacity: 1 }], { duration: 220, delay: hr * 14 + d * 6 });
    });
  });
  const every = cell * 3 >= 44 ? 3 : 6; // keep the hour labels apart on a phone
  for (let hr = 0; hr < 24; hr += every) {
    svgEl("text", { x: left + hr * cell, y: height - 6, class: "tick" }, svg).textContent = `${String(hr).padStart(2, "0")}:00`;
  }
  const ring = svgEl("rect", { width: cell - 2, height: rowH - 2, rx: 3, class: "cell-ring", visibility: "hidden" }, svg);
  let cursor = [...peak];
  const read = (d, hr) => ({
    title: `${heat.days[d]}, ${String(hr).padStart(2, "0")}:00 to ${String(hr + 1).padStart(2, "0")}:00`,
    rows: [{ key: "protected", value: count(heat.counts[d][hr]), label: "flagged transfers" }],
  });
  const point = (d, hr, x, y) => {
    cursor = [d, hr];
    ring.setAttribute("x", left + hr * cell);
    ring.setAttribute("y", d * rowH);
    ring.setAttribute("visibility", "visible");
    showTip(() => read(d, hr), x, y);
  };
  const leave = () => { ring.setAttribute("visibility", "hidden"); hideTip(); };
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const hr = Math.floor((e.clientX - box.left - left) / cell);
    const d = Math.floor((e.clientY - box.top) / rowH);
    if (hr < 0 || hr > 23 || d < 0 || d > 6) return leave();
    point(d, hr, e.clientX, e.clientY);
  });
  svg.addEventListener("pointerleave", leave);
  const atCursor = () => {
    const r = cells[cursor[0] * 24 + cursor[1]].getBoundingClientRect();
    point(cursor[0], cursor[1], r.right, r.top);
  };
  svg.addEventListener("focus", atCursor);
  svg.addEventListener("blur", leave);
  svg.addEventListener("keydown", (e) => {
    const moves = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };
    if (!moves[e.key]) return;
    e.preventDefault();
    cursor = [Math.min(6, Math.max(0, cursor[0] + moves[e.key][0])), Math.min(23, Math.max(0, cursor[1] + moves[e.key][1]))];
    atCursor();
  });
  plot.replaceChildren(svg);
  scale(card, max);
  const dayTotals = heat.counts.map((row) => row.reduce((a, b) => a + b, 0));
  const all = dayTotals.reduce((a, b) => a + b, 0);
  const banking = heat.counts.reduce((sum, row) => sum + row.slice(10, 17).reduce((a, b) => a + b, 0), 0);
  const hour = (hr) => `${String(hr).padStart(2, "0")}:00`;
  const facts = [
    ["Busiest hour", `${FULL_DAYS[peak[0]]} ${hour(peak[1])} to ${hour(peak[1] + 1)}, ${count(heat.counts[peak[0]][peak[1]])} flagged`],
    ["Busiest day", FULL_DAYS[dayTotals.indexOf(Math.max(...dayTotals))]],
    ["In banking hours (10:00 to 17:00)", share(banking, all)],
  ];
  card.querySelector(".facts").replaceChildren(...facts.map(([k, v]) => h("div", {}, h("dt", { text: k }), h("dd", { text: v }))));
  table(card, "Flagged transfers by day and hour (India time)", ["Hour", ...heat.days],
    Array.from({ length: 24 }, (_, hr) => [`${String(hr).padStart(2, "0")}:00`, ...heat.counts.map((row) => count(row[hr]))]));
}

function drawMap(card, states, animated) {
  const plot = card.querySelector(".plot");
  const byCode = Object.fromEntries(states.map((s) => [s.code, s]));
  const max = Math.max(1, ...states.map((s) => s.cases));
  const width = Math.min(Math.max(plot.clientWidth, 260), 420);
  const size = width / 8;
  const height = size * 7;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "group", "aria-label": "Cases by state" });
  TILES.forEach(([code, col, row]) => {
    const s = byCode[code];
    const level = s ? bucket(s.cases, max) : 0;
    const tile = svgEl("g", { class: s ? "tile" : "tile none", transform: `translate(${col * size} ${row * size})` }, svg);
    const inner = svgEl("g", {}, tile);
    svgEl("rect", { width: size - 3, height: size - 3, rx: 6, style: `fill: ${seq(level)}` }, inner);
    svgEl("text", {
      x: (size - 3) / 2, y: (size - 3) / 2, "text-anchor": "middle", "dominant-baseline": "central",
      class: level >= 4 ? "tile-code on-dark" : "tile-code",
    }, inner).textContent = code; // prettier-ignore
    const name = STATE_NAMES[code] || code;
    if (s) {
      tile.setAttribute("tabindex", 0);
      tile.setAttribute("role", "img");
      tile.setAttribute("aria-label", `${name}: ${s.cases} cases, ${s.scams_stopped} scams stopped, ${rupees(s.money_protected)} protected`);
      hover(tile, () => ({
        title: name,
        rows: [
          { key: "protected", value: count(s.cases), label: "cases" },
          { value: count(s.scams_stopped), label: "scams stopped" },
          { value: money(s.money_protected), label: "protected" },
        ],
      }), tile);
    } else {
      hover(tile, () => ({ title: name, rows: [{ value: "No", label: "Kavach branches yet" }] }), tile);
    }
    if (animated) {
      inner.style.transformBox = "fill-box";
      inner.style.transformOrigin = "center";
      animate(inner, [{ opacity: 0, transform: "scale(0.9)" }, { opacity: 1, transform: "scale(1)" }], { duration: 320, delay: (row + col) * 25 });
    }
  });
  plot.replaceChildren(svg);
  scale(card, max);
  table(card, "Cases by state", ["State", "Cases", "Scams stopped", "Money protected"],
    states.map((s) => [s.name, count(s.cases), count(s.scams_stopped), rupees(s.money_protected)]));
}

function drawRanking(card, animated) {
  const rows = data[rankBy];
  const branches = rankBy === "branches";
  $("t-rank").textContent = branches ? "Busiest branches" : "Busiest cities";
  const max = Math.max(1, ...rows.map((r) => r.cases));
  const body = rows.map((r, i) => {
    const fill = h("span", { class: "bar-fill", style: `width: ${(r.cases / max) * 100}%` });
    if (animated) animate(fill, [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { delay: 60 + i * 35, duration: 600 });
    return h(
      "tr",
      {},
      h("td", { class: "num muted", text: String(i + 1) }),
      h("th", { scope: "row" }, h("span", { text: r.name }), h("span", { class: "muted small", text: branches ? `${r.city}, ${STATE_NAMES[r.state] || r.state}` : STATE_NAMES[r.state] || r.state })),
      h("td", { class: "rank-bar" }, h("span", { class: "bar-track" }, fill)),
      h("td", { class: "num", text: count(r.cases) }),
      h("td", { class: "num", text: count(r.scams_stopped) }),
      h("td", { class: "num", text: money(r.money_protected) }),
    );
  });
  card.querySelector(".plot").replaceChildren(
    h(
      "div",
      { class: "table-scroll" },
      h(
        "table",
        { class: "rank" },
        h("caption", { class: "visually-hidden", text: `Top ten ${rankBy} by cases` }),
        h("thead", {}, h("tr", {},
          h("th", { scope: "col", class: "num", text: "Rank" }),
          h("th", { scope: "col", text: branches ? "Branch" : "City" }),
          h("th", { scope: "col", class: "rank-bar", text: "" }),
          h("th", { scope: "col", class: "num", text: "Cases" }),
          h("th", { scope: "col", class: "num", text: "Scams stopped" }),
          h("th", { scope: "col", class: "num", text: "Money protected" }),
        )), // prettier-ignore
        h("tbody", {}, ...body),
      ),
    ),
  );
}

// --- KPI tiles ----------------------------------------------------------------------------------

function countUp(node, to, format, animated) {
  if (!animated || reduceMotion.matches || to === null) {
    node.textContent = to === null ? "None yet" : format(to);
    return;
  }
  const whole = format === count;
  const start = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - start) / 700);
    const eased = 1 - (1 - t) ** 3;
    const value = to * eased;
    node.textContent = format(whole ? Math.round(value) : t < 1 ? Math.round(value * 10) / 10 : to);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// Rates and medians compare directly. Counts and money, while this period is still running, show
// as a share of the whole last period: a part-week against a full week is neither good nor bad.
const SHARE_KEYS = new Set(["money_protected", "scams_stopped", "flagged", "genuine_cleared"]);
function change(kpi, comparison) {
  const { value, previous, key, rise_is_good: good } = kpi;
  const label = comparison.previous;
  const format = KPI_FORMAT[key];
  if (value === null || previous === null) return { text: `Nothing to compare with ${label}`, tone: "flat" };
  if (comparison.partial && SHARE_KEYS.has(key)) {
    const text = previous ? `${percent(value / previous)} of ${label}'s total (${format(previous)})` : `None ${label}`;
    return { text, tone: "flat" };
  }
  const diff = value - previous;
  let text;
  if (key === "false_alarm_rate") {
    const points = Math.round(diff * 100);
    text = points ? `${Math.abs(points)} points ${points > 0 ? "higher" : "lower"} than ${label}` : `The same as ${label}`;
  } else if (!previous) {
    text = diff ? `Up from none ${label}` : `The same as ${label}`;
  } else {
    const pct = Math.round((diff / previous) * 100);
    text = pct ? `${Math.abs(pct)}% ${pct > 0 ? "more" : "less"} than ${label}` : `About the same as ${label}`;
  }
  const tone = good === null || diff === 0 ? "flat" : diff > 0 === good ? "good" : "bad";
  return { text: `${text} (${format(previous)})`, tone };
}

function spark(values, hero) {
  const width = 120, height = 32;
  const max = Math.max(1, ...values.filter((v) => v !== null));
  const points = values.map((v, i) => [
    values.length > 1 ? (i / (values.length - 1)) * (width - 4) + 2 : width / 2,
    height - 3 - ((v ?? 0) / max) * (height - 6),
  ]);
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, width, height, class: hero ? "spark on-field" : "spark", "aria-hidden": "true" });
  svgEl("path", { d: points.map(([x, y], i) => `${i ? "L" : "M"}${x},${y}`).join("") }, svg);
  const [x, y] = points.at(-1);
  svgEl("circle", { cx: x, cy: y, r: 3 }, svg);
  return svg;
}

function drawKpis(kpis, comparison, animated) {
  $("kpi-title").textContent = comparison.current;
  const grid = $("kpis");
  grid.replaceChildren(
    ...kpis.map((kpi, i) => {
      const hero = i === 0;
      const value = h("p", { class: "kpi-value" });
      const { text, tone } = change(kpi, comparison);
      const tile = h(
        "article",
        { class: hero ? "kpi kpi-hero" : "kpi" },
        h("h3", { class: "kpi-label", text: kpi.label }),
        value,
        h("p", { class: `kpi-change ${tone}`, text }),
        spark(kpi.spark, hero),
      );
      countUp(value, kpi.value, KPI_FORMAT[kpi.key], animated);
      if (animated) animate(tile, [{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }], { duration: 320, delay: i * 50 });
      return tile;
    }),
  );
}

// --- the page -----------------------------------------------------------------------------------

function render(animated) {
  if (!data) return;
  const word = WORD[period];
  $("range").textContent = period === "years"
    ? `Every year since the history starts: ${longDate(data.range.from)} to ${longDate(data.range.to)}`
    : `The last 12 ${word}s: ${longDate(data.range.from)} to ${longDate(data.range.to)}`;
  drawKpis(data.kpis, data.comparison, animated);
  drawOutcomes($("c-outcomes"), data.series, animated);
  drawDonut($("c-mix"), OUTCOMES.map(([k, l]) => [k, l, data.outcomes[k] || 0]), "cases", animated);
  drawMoney($("c-money"), data.series, animated);
  drawDonut($("c-entry"), ENTRY_POINTS.map(([k, l]) => [k, l, data.entry_points[k] || 0]), "flagged", animated);
  drawHeatmap($("c-heat"), data.heatmap, animated);
  drawMap($("c-map"), data.states, animated);
  drawBars($("c-authority"), data.authorities.map((a) => ({ label: a.name, value: a.count })), "Who scammers posed as", animated);
  drawAges($("c-age"), data.age_bands, animated);
  drawBars($("c-channel"), CHANNELS.map(([k, l]) => ({ label: l, value: data.channels[k] || 0 })), "How customers answered", animated);
  drawRanking($("c-rank"), animated);
  for (const card of document.querySelectorAll(".chart [data-table]")) syncTable(card.closest(".chart"));
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...options });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401) {
    showSignIn();
    throw new Error("Please sign in again.");
  }
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}

async function load() {
  const ticket = ++loadSeq;
  const board = $("board");
  board.classList.add("is-loading");
  board.setAttribute("aria-busy", "true");
  $("load-error").textContent = "";
  try {
    const result = await api(`/api/staff/insights?period=${period}`);
    if (ticket !== loadSeq) return; // a newer choice is already loading
    data = result;
    render(true);
  } catch (error) {
    if (ticket === loadSeq) $("load-error").textContent = `Insights could not load: ${error.message}`;
  } finally {
    if (ticket === loadSeq) {
      board.classList.remove("is-loading");
      board.removeAttribute("aria-busy");
    }
  }
}

// --- the morning digest -------------------------------------------------------------------------

function figure(label, value, notes) {
  return h(
    "div",
    {},
    h("dt", { text: label }),
    h("dd", {}, h("span", { class: "figure", text: value }), ...notes.map((n) => h("span", { class: "muted small", text: n }))),
  );
}

function renderDigest(digest) {
  const has = Boolean(digest);
  $("digest-empty").classList.toggle("hidden", has);
  for (const id of ["digest-summary", "digest-figures", "digest-facts", "digest-meta"]) $(id).classList.toggle("hidden", !has);
  if (!has) {
    $("digest-day").textContent = "";
    return;
  }
  const n = digest.numbers;
  const day = new Date(`${n.day}T00:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", weekday: "long" });
  $("digest-day").textContent = longDate(n.day, true);
  const summary = $("digest-summary");
  summary.textContent = digest.summary || "The back-office agent was not available, so this digest has the numbers only.";
  summary.classList.toggle("muted", !digest.summary);
  const usual = n.same_weekday_average;
  const before = n.previous_day;
  $("digest-figures").replaceChildren(
    figure("Transfers flagged", count(n.flagged), [`Day before: ${count(before.flagged)}`, `Usual for a ${day}: ${usual.flagged}`]),
    figure("Scams stopped", count(n.scams_stopped), [`Day before: ${count(before.scams_stopped)}`, `Usual: ${usual.scams_stopped}`]),
    figure("Money protected", money(n.money_protected), [`Day before: ${money(before.money_protected)}`, `Usual: ${money(usual.money_protected)}`]),
    figure("Genuine customers cleared", count(n.genuine_cleared), [n.false_alarm_rate ? `${percent(n.false_alarm_rate)} were held, then released` : "None were held"]),
  );
  const facts = [
    ["Most impersonated", n.top_authority],
    ["Busiest city", n.busiest_city],
    ["Busiest hour", n.busiest_hour === null ? null : `${String(n.busiest_hour).padStart(2, "0")}:00 to ${String(n.busiest_hour + 1).padStart(2, "0")}:00`],
    ["Median time to a decision", n.median_decision_minutes === null ? null : `${n.median_decision_minutes} minutes`],
  ].filter(([, v]) => v);
  $("digest-facts").replaceChildren(...facts.map(([k, v]) => h("div", {}, h("dt", { text: k }), h("dd", { text: v }))));
  const made = new Date(digest.created_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  $("digest-meta").textContent = `Made by ${digest.created_by}, ${made}. Code counted every number; the back-office agent only wrote the summary from them.`;
}

async function loadDigest() {
  try {
    renderDigest((await api("/api/staff/digest")).digest);
  } catch (error) {
    $("digest-error").textContent = `The digest could not load: ${error.message}`;
  }
}

async function makeDigest() {
  const button = $("digest-make");
  button.disabled = true;
  button.textContent = "Writing the digest…";
  $("digest-error").textContent = "";
  try {
    renderDigest((await api("/api/staff/digest", { method: "POST" })).digest);
    animate($("digest"), [{ opacity: 0.4 }, { opacity: 1 }], { duration: 320 });
  } catch (error) {
    $("digest-error").textContent = `No digest made: ${error.message}`;
  } finally {
    button.disabled = false;
    button.textContent = "Generate now";
  }
}

// --- sign-in and wiring -------------------------------------------------------------------------

function showSignIn() {
  $("content").classList.add("hidden");
  $("signin").classList.remove("hidden");
  $("logout").classList.add("hidden");
  $("me").textContent = "";
}

async function init() {
  $("logout").addEventListener("click", async () => {
    await fetch("/api/staff/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    showSignIn();
  });
  const { staff } = await api("/api/staff/session").catch(() => ({ staff: null }));
  if (!staff) return showSignIn();
  $("me").textContent = `${staff.name}, ${ROLE_LABELS[staff.role] || staff.role}, ${staff.branch}`;
  $("logout").classList.remove("hidden");
  $("content").classList.remove("hidden");

  for (const button of document.querySelectorAll("[data-period]")) {
    button.addEventListener("click", () => {
      if (period === button.dataset.period) return;
      period = button.dataset.period;
      for (const b of document.querySelectorAll("[data-period]")) b.setAttribute("aria-pressed", String(b === button));
      load();
    });
  }
  for (const button of document.querySelectorAll("[data-rank]")) {
    button.addEventListener("click", () => {
      rankBy = button.dataset.rank;
      for (const b of document.querySelectorAll("[data-rank]")) b.setAttribute("aria-pressed", String(b === button));
      if (data) drawRanking($("c-rank"), true);
    });
  }
  for (const button of document.querySelectorAll("[data-table]")) {
    button.addEventListener("click", () => {
      const card = button.closest(".chart");
      if (tablesOpen.has(card.id)) tablesOpen.delete(card.id);
      else tablesOpen.add(card.id);
      syncTable(card);
    });
  }
  $("digest-make").addEventListener("click", makeDigest);

  // Redraw to the new width, without the entrance, when the layout changes size.
  let lastWidth = 0;
  let pending = 0;
  new ResizeObserver(([entry]) => {
    const width = Math.round(entry.contentRect.width);
    if (width === lastWidth) return;
    lastWidth = width;
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => render(false));
  }).observe($("board"));
  addEventListener("scroll", hideTip, { passive: true });

  await Promise.all([loadDigest(), load()]);
}

init();
