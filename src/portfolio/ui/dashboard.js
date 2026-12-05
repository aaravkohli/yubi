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
  const trades = node("button", "View account trades");
  trades.onclick = () => {
    el("detail").close();
    drillIntoTrades("trade-account", id);
  };
  const holdings = Object.entries(account.ending_shares);
  show(id, [
    row("Closing portfolio value", money(account.ending_nav_cents)),
    row("Closing cash", money(account.ending_cash_cents)),
    row("Fees paid", money(account.fees_cents)),
    row(
      "Sessions with a closing exception",
      number(account.exposure_exception_sessions),
    ),
    trades,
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
let tradePage = 0;
let filteredFills = [];
let displayedDay;
let drawdowns;

function options(id, label, values) {
  el(id).replaceChildren(new Option(label, ""));
  for (const value of values) el(id).add(new Option(value, value));
}

function resetTradeFilters() {
  for (const id of ["trade-day", "trade-account", "trade-symbol", "trade-side"])
    el(id).value = "";
}

function allocationRows() {
  const values = new Map();
  let cash = 0;
  for (const account of Object.values(run.summary.account_results)) {
    cash += account.ending_cash_cents;
    for (const [symbol, units] of Object.entries(account.ending_shares)) {
      const price = run.instruments[symbol].mark.price_cents;
      values.set(symbol, (values.get(symbol) || 0) + units * price);
    }
  }
  const positions = [...values.entries()].map(([symbol, value]) => {
    const asset = run.instruments[symbol];
    return {
      symbol,
      value,
      label:
        asset.sleeve +
        " · Tier " +
        asset.risk_tier +
        " · Mark " +
        date(asset.mark.day),
    };
  });
  positions.push({ symbol: null, value: cash, label: "Cash balance" });
  positions.sort((a, b) => b.value - a.value);
  el("allocation-rows").replaceChildren(
    ...positions.map((position) => {
      const weight = (100 * position.value) / run.summary.ending_nav_cents;
      const item = node("div", "", "allocation-row");
      const symbol = node(
        position.symbol === null ? "strong" : "button",
        position.symbol ?? "Cash",
        "asset-name",
      );
      if (position.symbol !== null)
        symbol.onclick = () => drillIntoTrades("trade-symbol", position.symbol);
      const bar = document.createElement("progress");
      bar.max = 100;
      bar.value = weight;
      bar.setAttribute(
        "aria-label",
        (position.symbol ?? "Cash") + " allocation",
      );
      item.append(
        symbol,
        node("small", position.label),
        bar,
        node("span", weight.toFixed(2) + "% · " + money(position.value)),
      );
      return item;
    }),
  );
}

function filterTrades() {
  const account = el("trade-account").value;
  const symbol = el("trade-symbol").value;
  const side = el("trade-side").value;
  const day = el("trade-day").value;
  filteredFills = run.fills
    .filter(
      (fill) =>
        (!account || fill.account_id === account) &&
        (!symbol || fill.symbol === symbol) &&
        (!side || fill.side === side) &&
        (!day || fill.day === day),
    )
    .reverse();
  let notional = 0,
    fees = 0;
  for (const fill of filteredFills) {
    notional += fill.price_cents * fill.units;
    fees += fill.fee_cents;
  }
  el("trade-totals").textContent =
    number(filteredFills.length) +
    " fills · " +
    money(notional) +
    " traded · " +
    money(fees) +
    " fees";
  tradePage = 0;
  tradeRows();
}

function tradeRows() {
  const start = tradePage * pageSize;
  const body = el("trade-rows");
  body.replaceChildren();
  for (const fill of filteredFills.slice(start, start + pageSize)) {
    const tr = document.createElement("tr");
    const dateCell = document.createElement("td");
    const detail = node("button", date(fill.day), "asset-name");
    detail.title = "View execution details";
    detail.onclick = () =>
      show("Execution details", [
        row("Session", date(fill.day)),
        row("Order ID", fill.order_id),
        row("Account", fill.account_id),
        row("Asset", fill.symbol),
        row("Side", fill.side),
        row("Shares traded", number(fill.units)),
        row("Price per share", money(fill.price_cents)),
        row("Trade value", money(fill.units * fill.price_cents)),
        row("Fee", money(fill.fee_cents)),
        row("Cash after fill", money(fill.cash_after_cents)),
        row("Shares held after fill", number(fill.units_after)),
        row("Account revision", number(fill.revision)),
      ]);
    dateCell.append(detail);
    tr.append(dateCell);
    for (const value of [
      fill.account_id,
      fill.symbol,
      fill.side,
      number(fill.units),
      money(fill.price_cents),
      money(fill.fee_cents),
    ]) {
      tr.append(node("td", value));
    }
    body.append(tr);
  }
  el("trade-count").textContent = filteredFills.length
    ? start +
      1 +
      "–" +
      Math.min(start + pageSize, filteredFills.length) +
      " of " +
      number(filteredFills.length)
    : "No fills match these filters.";
  el("trade-prev").disabled = tradePage === 0;
  el("trade-next").disabled = start + pageSize >= filteredFills.length;
}

function drillIntoTrades(control, value) {
  resetTradeFilters();
  el(control).value = value;
  filterTrades();
  el("tradeheading").focus();
  el("trades").scrollIntoView({ block: "start" });
}

for (const id of ["trade-day", "trade-account", "trade-symbol", "trade-side"])
  el(id).onchange = filterTrades;
el("reset-trades").onclick = () => {
  resetTradeFilters();
  filterTrades();
};
el("trade-prev").onclick = () => {
  tradePage--;
  tradeRows();
};
el("trade-next").onclick = () => {
  tradePage++;
  tradeRows();
};
el("day-trades").onclick = () => drillIntoTrades("trade-day", displayedDay);
el("measure").onchange = draw;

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
  const measure = el("measure").value;
  const values = series.map((d) => {
    if (measure === "drawdown") return drawdowns.get(d.day);
    if (measure === "fills") return d.fills;
    return d.nav_cents / 100;
  });
  const pad = Math.max(
    measure === "drawdown" ? 0.05 : 1,
    (Math.max(...values) - Math.min(...values)) * 0.09,
  );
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
  displayedDay = series[i].day;
  const labels = {
    nav: "Closing value " + money(series[i].nav_cents),
    fills: number(series[i].fills) + " fills",
    drawdown: drawdowns.get(displayedDay).toFixed(2) + "% drawdown",
  };
  el("readout").textContent = date(displayedDay) + " · " + labels[measure];
}
function render() {
  run = data.runs[el("scenario").value];
  page = 0;
  point = null;
  const s = run.summary;
  let peak = s.initial_nav_cents;
  drawdowns = new Map(
    run.closes.map((close) => {
      peak = Math.max(peak, close.nav_cents);
      return [close.day, (100 * (peak - close.nav_cents)) / peak];
    }),
  );
  options("trade-account", "All accounts", Object.keys(s.account_results));
  options(
    "trade-symbol",
    "All traded assets",
    Array.from(new Set(run.fills.map((f) => f.symbol))).sort(),
  );
  el("trade-day").min = s.first_session;
  el("trade-day").max = s.last_session;
  resetTradeFilters();
  filterTrades();
  allocationRows();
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
canvas.onclick = () => drillIntoTrades("trade-day", displayedDay);
canvas.onkeydown = (event) => {
  if (event.key === "Enter") {
    drillIntoTrades("trade-day", displayedDay);
    return;
  }
  if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  const last = Math.min(run.closes.length, range) - 1;
  const step = event.key === "ArrowRight" ? 1 : -1;
  point = Math.max(0, Math.min(last, (point ?? last) + step));
  draw();
};
new ResizeObserver(draw).observe(canvas.parentElement);
render();
