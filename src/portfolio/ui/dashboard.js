"use strict";
const data = JSON.parse(document.querySelector("#data").textContent);
const el = (id) => document.getElementById(id);
const number = (value) => value.toLocaleString("en-US");
const money = (cents) =>
  (cents / 100).toLocaleString("en-US", { maximumFractionDigits: 2 });
const percent = (n) => (n > 0 ? "+" : "") + n.toFixed(2) + "%";
const date = (iso) =>
  new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
let run,
  page = 0,
  range = Infinity,
  point = null;
const pageSize = 8;

function node(tag, value, className) {
  const result = document.createElement(tag);
  result.textContent = value;
  if (className) result.className = className;
  return result;
}
function row(label, value) {
  const item = node("div", "", "auditrow");
  item.append(node("span", label), node("strong", value));
  return item;
}
function show(title, content) {
  el("dialogtitle").textContent = title;
  el("dialogbody").replaceChildren(...content);
  el("detail").setAttribute("aria-labelledby", "dialogtitle");
  el("detail").showModal();
}
function accountDetails(id, account) {
  const holdings = Object.entries(account.ending_shares);
  show(id, [
    row("Closing portfolio value", money(account.ending_nav_cents)),
    row("Closing cash", money(account.ending_cash_cents)),
    row("Fees paid", money(account.fees_cents)),
    row(
      "Sessions with a closing exception",
      number(account.exposure_exception_sessions),
    ),
    node("h3", "Closing holdings"),
    ...(holdings.length
      ? holdings.map(([symbol, units]) =>
          row(symbol, number(units) + " shares"),
        )
      : [node("p", "This account closed entirely in cash.")]),
  ]);
}
function accounts() {
  const term = el("search").value.toLowerCase().trim();
  const all = Object.entries(run.summary.account_results).filter(([id]) =>
    id.toLowerCase().includes(term),
  );
  const start = page * pageSize;
  const body = el("accounts");
  body.replaceChildren();
  for (const [id, account] of all.slice(start, start + pageSize)) {
    const tr = document.createElement("tr");
    const first = document.createElement("td");
    const link = node("button", id, "account");
    link.onclick = () => accountDetails(id, account);
    first.append(link);
    tr.append(
      first,
      node("td", money(account.ending_nav_cents)),
      node(
        "td",
        percent(account.return_pct),
        account.return_pct < 0 ? "negative" : "positive",
      ),
      node("td", account.max_drawdown_pct.toFixed(2) + "%"),
      node("td", number(account.fills)),
    );
    body.append(tr);
  }
  el("count").textContent = all.length
    ? start +
      1 +
      "–" +
      Math.min(start + pageSize, all.length) +
      " of " +
      all.length +
      " accounts"
    : "No accounts match your search.";
  el("prev").disabled = page === 0;
  el("next").disabled = start + pageSize >= all.length;
}
function exceptionLog() {
  const entries = [];
  for (const close of run.closes) {
    for (const [id, rules] of Object.entries(close.exposure_exceptions)) {
      const entry = node("div", "", "log");
      entry.append(
        node("strong", date(close.day) + " · " + id),
        node("small", "Open: " + (rules.open.join(", ") || "Clear")),
        node("small", "Close: " + (rules.close.join(", ") || "Clear")),
      );
      entries.push(entry);
    }
  }
  show(
    "Exposure exception log",
    entries.length ? entries : [node("p", "No exposure exceptions recorded.")],
  );
}
const canvas = el("curve");
const axisFormat = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 2,
});
const left = 52,
  right = 12;
function draw() {
  if (!run) return;
  const series = run.closes.slice(-range);
  const width = canvas.clientWidth,
    height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  const values = series.map((d) => d.nav_cents / 100);
  const pad = Math.max(1, (Math.max(...values) - Math.min(...values)) * 0.09);
  const min = Math.min(...values) - pad,
    max = Math.max(...values) + pad;
  const bottom = height - 25;
  const x = (index) =>
    left + ((width - left - right) * index) / Math.max(1, series.length - 1);
  const y = (value) => 8 + ((bottom - 8) * (max - value)) / (max - min);
  ctx.font = "11px Arial";
  ctx.fillStyle = "#526671";
  for (let i = 0; i <= 3; i++) {
    const v = min + ((max - min) * i) / 3;
    ctx.fillText(axisFormat.format(v), 0, y(v) + 3);
    ctx.strokeStyle = "#dce4df";
    ctx.beginPath();
    ctx.moveTo(left, y(v));
    ctx.lineTo(width - right, y(v));
    ctx.stroke();
  }
  [...new Set([0, Math.floor(series.length / 2), series.length - 1])].forEach(
    (i, n) => {
      ctx.textAlign = ["left", "center", "right"][n];
      ctx.fillText(date(series[i].day), x(i), height - 4);
    },
  );
  const line = new Path2D();
  values.forEach((v, i) =>
    i ? line.lineTo(x(i), y(v)) : line.moveTo(x(0), y(v)),
  );
  const area = new Path2D(line);
  area.lineTo(x(values.length - 1), bottom);
  area.lineTo(x(0), bottom);
  area.closePath();
  ctx.fillStyle = "rgba(0,117,96,.085)";
  ctx.fill(area);
  ctx.strokeStyle = "#007560";
  ctx.lineWidth = 2;
  ctx.stroke(line);
  const i = point ?? series.length - 1;
  ctx.beginPath();
  ctx.arc(x(i), y(values[i]), 4, 0, Math.PI * 2);
  ctx.fillStyle = "#007560";
  ctx.fill();
  el("readout").textContent =
    date(series[i].day) + "  ·  Closing value " + money(series[i].nav_cents);
}
function render() {
  run = data.runs[el("scenario").value];
  page = 0;
  point = null;
  const s = run.summary;
  el("period").textContent =
    date(s.first_session) +
    " – " +
    date(s.last_session) +
    "  ·  " +
    s.accounts +
    " accounts";
  const metrics = [
    ["Closing portfolio value", money(s.ending_nav_cents), ""],
    [
      "Total return",
      percent(s.total_return_pct),
      s.total_return_pct < 0 ? "negative" : "positive",
    ],
    ["Maximum drawdown", s.aggregate_max_drawdown_pct.toFixed(2) + "%", ""],
    ["Audited fills", number(s.fills), ""],
  ];
  el("metrics").replaceChildren(
    ...metrics.map(([label, value, color]) => {
      const block = node("div", "", "metric");
      block.append(node("small", label), node("strong", value, color));
      return block;
    }),
  );
  el("audit").replaceChildren(
    row("Trade-caused breaches", s.compliance_breaches_from_fills),
    row("Unsuitable trades", s.executed_unsuitable_trades),
    row("Opening exceptions¹", s.opening_exposure_exception_account_sessions),
    row("Closing exceptions¹", s.closing_exposure_exception_account_sessions),
    node("small", "¹ Counted per account per session."),
  );
  el("seed").textContent =
    (data.seed === null ? "Evaluation input" : "Seed " + data.seed) +
    "  ·  " +
    s.sessions +
    " sessions";
  draw();
  accounts();
}
for (const name of Object.keys(data.runs))
  el("scenario").add(new Option(name, name));
el("scenario").disabled = Object.keys(data.runs).length === 1;
el("scenario").onchange = render;
el("inspect").onclick = exceptionLog;
el("dismiss").onclick = () => el("detail").close();
el("prev").onclick = () => {
  page--;
  accounts();
};
el("next").onclick = () => {
  page++;
  accounts();
};
el("search").oninput = () => {
  page = 0;
  accounts();
};
document.querySelectorAll("[data-range]").forEach((button) => {
  button.onclick = () => {
    range =
      button.dataset.range === "all" ? Infinity : Number(button.dataset.range);
    point = null;
    document
      .querySelectorAll("[data-range]")
      .forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    draw();
  };
});
canvas.onpointermove = (event) => {
  const fraction =
    (event.clientX - canvas.getBoundingClientRect().left - left) /
    (canvas.clientWidth - right - left);
  point = Math.round(
    Math.max(0, Math.min(1, fraction)) *
      (Math.min(run.closes.length, range) - 1),
  );
  draw();
};
canvas.onpointerleave = () => {
  point = null;
  draw();
};
canvas.onkeydown = (event) => {
  if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  const last = Math.min(run.closes.length, range) - 1;
  const step = event.key === "ArrowRight" ? 1 : -1;
  point = Math.max(0, Math.min(last, (point ?? last) + step));
  draw();
};
new ResizeObserver(draw).observe(canvas.parentElement);
render();
