function fmtPct(v, signed = true, digits = 2) {
  if (v == null || Number.isNaN(v)) return "—";
  const prefix = signed && v > 0 ? "+" : "";
  return prefix + Number(v).toFixed(digits) + "%";
}

function fmtNum(v, signed = false, digits = 2) {
  if (v == null || Number.isNaN(v)) return "—";
  const prefix = signed && v > 0 ? "+" : "";
  return prefix + Number(v).toFixed(digits);
}

function addCell(row, text, className = "") {
  const td = row.insertCell();
  td.textContent = text;
  if (className) td.className = className;
  return td;
}

function renderKpiStrip(t, lseg) {
  const strip = document.getElementById("kpi-strip");
  const fullRow = lseg ? lseg.summary_table[lseg.summary_table.length - 1] : null;
  const ewRow = lseg ? lseg.summary_table[0] : null;
  const yhFull = t.stats_full.upgraded;
  const cards = [
    {
      label: "Live 22-Market Exposure",
      value: `${t.gross_exposure_pct.toFixed(1)}% Gross`,
      sub: `Net ${fmtPct(t.net_exposure_pct, true, 1)} · Cash ${t.cash_reserve_pct.toFixed(1)}% · ${t.as_of}`,
    },
    {
      label: "11-Year Full Sharpe (16–26)",
      value: fullRow ? fmtNum(fullRow.full_sharpe, true, 3) : fmtNum(yhFull.sharpe, true, 3),
      sub: fullRow
        ? `CAGR ${fmtPct(fullRow.cagr)} · @2× Cost ${fmtNum(fullRow.full_2x_sharpe, true, 3)}`
        : `Yahoo CAGR ${fmtPct(yhFull.cagr)}`,
    },
    {
      label: "Out-of-Sample Sharpe (24–26)",
      value: fullRow ? fmtNum(fullRow.oos_sharpe, true, 3) : "—",
      sub: fullRow ? `In-Sample (16–23) ${fmtNum(fullRow.is_sharpe, true, 3)} · 16–19 ${fmtNum(fullRow.sh_16_19, true, 2)}` : "LSEG .BCOM*",
    },
    {
      label: "11-Year Max Drawdown",
      value: fullRow ? fmtPct(fullRow.mdd, true, 1) : fmtPct(yhFull.mdd, true, 1),
      sub: ewRow ? `vs Equal-Weight Long ${fmtPct(ewRow.mdd, true, 1)} (Vol ${fullRow.vol.toFixed(2)}%)` : "10% Vol Cap",
    },
  ];
  strip.innerHTML = "";
  for (const c of cards) {
    const div = document.createElement("div");
    div.className = "kpi-card";
    div.innerHTML =
      `<div class="kpi-label">${c.label}</div>` +
      `<div class="kpi-value">${c.value}</div>` +
      `<div class="kpi-sub">${c.sub}</div>`;
    strip.appendChild(div);
  }
}

function renderDailyTracker(t) {
  const secBody = document.querySelector("#sector-table tbody");
  secBody.innerHTML = "";
  for (const s of (t.sector_summary || [])) {
    const row = secBody.insertRow();
    addCell(row, s.sector);
    addCell(row, String(s.count), "num");
    addCell(row, String(s.long_count), "num");
    addCell(row, String(s.short_count), "num");
    addCell(row, String(s.sideways_count), "num");
    addCell(row, fmtPct(s.net_weight_pct, true, 1), "num");
    addCell(row, s.budget_pct.toFixed(0) + "%", "num");
  }

  const nLong = t.market_states.filter((m) => m.weight_pct > 0.5).length;
  const nShort = t.market_states.filter((m) => m.weight_pct < -0.5).length;
  const nSide = t.market_states.filter((m) => m.trend_label === "Sideways").length;
  document.getElementById("positions").textContent =
    `Weekly set ${t.rebalance} · ${nLong} Long · ${nShort} Short · ${nSide} Sideways · Gross ${t.gross_exposure_pct.toFixed(1)}%`;

  if (t.average_hold != null) {
    document.getElementById("lifetime").textContent =
      `Average trade lifetime: Across 2016–${t.as_of.slice(0, 4)}, an uninterrupted directional futures position lasts ${Math.round(t.average_hold)} trading days on average ` +
      `(vs ${Math.round(t.naive_average_hold || 0)} trading days for the original monthly 63-day rule).`;
  }

  const tbody = document.querySelector("#state-table tbody");
  tbody.innerHTML = "";
  for (const m of t.market_states) {
    const row = tbody.insertRow();
    addCell(row, m.market);
    addCell(row, m.sector);
    addCell(row, fmtPct(m.ret_3m, true, 1), "num");
    addCell(row, fmtPct(m.ret_12m, true, 1), "num");
    addCell(row, fmtNum(m.skew_1y, true, 2), "num");
    addCell(row, m.trend_label);
    addCell(row, m.rv20.toFixed(1) + "%", "num");
    const regCell = row.insertCell();
    let cls = "badge badge-cash";
    if (m.regime === "Long") cls = "badge badge-long";
    else if (m.regime === "Short") cls = "badge badge-warn";
    else if (m.regime === "Sideways") cls = "badge badge-put";
    regCell.innerHTML = `<span class="${cls}">${m.regime}</span>`;
    addCell(row, fmtPct(m.weight_pct, true, 1), "num");
    addCell(row, m.opt_action);
  }

  const filter = document.getElementById("trend-sector-filter");
  function drawTrend() {
    const mode = filter.value;
    let traces;
    if (mode === "SECTORS") {
      traces = Object.entries(t.sector_momentum).map(([sec, y]) => ({
        name: sec, x: t.dates, y, mode: "lines", line: { width: 2.3 },
      }));
    } else {
      const mkts = t.market_states.filter((m) => m.sector === mode).map((m) => m.market);
      traces = mkts.map((m) => ({
        name: m, x: t.dates, y: t.momentum[m], mode: "lines", line: { width: 2 },
      }));
    }
    Plotly.react(
      "trend",
      traces,
      {
        hovermode: "x unified",
        margin: { t: 16, r: 16, b: 40, l: 52 },
        yaxis: { title: "63-session return (%)", ticksuffix: "%", zerolinewidth: 2, zerolinecolor: "#333" },
        legend: { orientation: "h", y: -0.18 },
      },
      { responsive: true, displaylogo: false }
    );
  }
  filter.addEventListener("change", drawTrend);
  drawTrend();

  const c = t.curves;
  Plotly.newPlot(
    "yahoo-equity-chart",
    [
      { name: "Daily 3-Book Proxy (Yahoo, 1.0×)", x: c.dates, y: c.upgraded, mode: "lines", line: { color: "#194e73", width: 2.4 } },
      { name: "Equal-weight long (22)", x: c.dates, y: c.ew_long, mode: "lines", line: { color: "#6c7a86", width: 1.7, dash: "dot" } },
      { name: "Original 63-day monthly (22)", x: c.dates, y: c.naive_63d, mode: "lines", line: { color: "#b55239", width: 1.7, dash: "dash" } },
    ],
    {
      hovermode: "x unified",
      margin: { t: 14, r: 14, b: 40, l: 50 },
      yaxis: { title: "Growth of 100" },
      legend: { orientation: "h", y: -0.22 },
    },
    { responsive: true, displaylogo: false }
  );
}

function renderCandlestickInspector(lseg) {
  const select = document.getElementById("candle-market");
  const meta = document.getElementById("candle-meta");
  const data = lseg.ohlc_inspector || {};
  const markets = Object.keys(data);
  if (!markets.length) return;
  select.innerHTML = "";
  for (const m of markets) {
    select.add(new Option(`${m} (${data[m].sector} · ${data[m].ric})`, m));
  }
  function draw() {
    const m = select.value;
    const d = data[m];
    const slopeStr = d.curve_slope_pct == null ? "n/a" : fmtPct(d.curve_slope_pct, true, 2);
    meta.textContent = `${d.ric} OHLC (${d.dates[0]} to ${d.dates[d.dates.length - 1]}) · Curve ${d.front_ric} vs ${d.ric}: ${slopeStr} (${d.curve_state})`;
    Plotly.react(
      "candle-chart",
      [
        { type: "candlestick", name: d.ric, x: d.dates, open: d.open, high: d.high, low: d.low, close: d.close },
        { type: "scatter", mode: "lines", name: "40d MA", x: d.dates, y: d.ma40, line: { color: "#194e73", width: 1.8, dash: "dot" } },
        { type: "scatter", mode: "lines", name: "120d MA", x: d.dates, y: d.ma120, line: { color: "#b55239", width: 1.8, dash: "dash" } },
      ],
      {
        hovermode: "x unified",
        margin: { t: 16, r: 16, b: 40, l: 60 },
        xaxis: { type: "date", rangeslider: { visible: false } },
        yaxis: { title: `${m} (${d.ric})`, automargin: true },
        legend: { orientation: "h", y: -0.18 },
      },
      { responsive: true, displaylogo: false }
    );
  }
  select.addEventListener("change", draw);
  draw();
}

function renderLiveOptionsTable(lseg) {
  const select = document.getElementById("live-opt-side");
  const tbody = document.querySelector("#live-options-table tbody");
  function draw() {
    const rows = select.value === "puts" ? (lseg.live_put_quotes || []) : (lseg.live_option_quotes || []);
    tbody.innerHTML = "";
    for (const q of rows) {
      const row = tbody.insertRow();
      const sign = q.type === "Put" ? "-" : "+";
      addCell(row, q.market);
      addCell(row, q.sector);
      addCell(row, q.option_ric);
      addCell(row, q.underlying_ric);
      addCell(row, fmtNum(q.underlying_settle, false, q.underlying_settle < 20 ? 3 : 2), "num");
      addCell(row, `${fmtNum(q.strike, false, q.strike < 20 ? 2 : 1)} (${sign}${Math.abs(q.otm_pct).toFixed(1)}%)`, "num");
      addCell(row, `${q.option_expiry} (${q.dte}d)`);
      addCell(row, q.bid != null && q.ask != null ? `${q.bid} / ${q.ask}` : "—", "num");
      addCell(row, q.spread_pct != null ? q.spread_pct.toFixed(1) + "%" : "—", "num");
      addCell(row, `${q.settle} (${q.settle_pct.toFixed(2)}%)`, "num");
      addCell(row, q.open_interest != null ? q.open_interest.toLocaleString() : "—", "num");
      const gateCell = row.insertCell();
      gateCell.innerHTML = q.quote_gate_pass
        ? '<span class="badge badge-long">PASS</span>'
        : '<span class="badge badge-fail">SKIP</span>';
    }
  }
  select.addEventListener("change", draw);
  draw();
}

function renderLsegStudy(lseg, t) {
  document.getElementById("lseg-asof").textContent = lseg.window;
  if (lseg.live_option_quotes && lseg.live_option_quotes.length) {
    document.getElementById("live-opt-date").textContent = lseg.live_option_quotes[0].quote_date;
  }

  const fullRow = lseg.summary_table[lseg.summary_table.length - 1];
  const futRow = lseg.summary_table[2];
  const ewRow = lseg.summary_table[0];
  const yhFull = t.stats_full.upgraded;
  document.getElementById("estimate").textContent =
    `From ${lseg.window}, the full simplified strategy (3 futures books + 3-rule monthly options) earned ${fmtPct(fullRow.cagr)} CAGR ` +
    `with ${fullRow.vol.toFixed(2)}% annualized volatility, a ${fmtNum(fullRow.full_sharpe, true, 3)} Sharpe ratio (${fmtNum(fullRow.full_2x_sharpe, true, 3)} at 2× trading costs), ` +
    `and a ${fmtPct(fullRow.mdd, true, 1)} maximum drawdown — versus ${fmtPct(ewRow.cagr)} CAGR, ${fmtNum(ewRow.full_sharpe, true, 3)} Sharpe, and ${fmtPct(ewRow.mdd, true, 1)} drawdown for an equal-weight long commodity basket. ` +
    `The carry-free daily Yahoo proxy earned ${fmtPct(yhFull.cagr)} CAGR and ${fmtNum(yhFull.sharpe, true, 3)} Sharpe over 2016–${t.as_of.slice(0, 4)}.`;

  // Component table
  const bBody = document.querySelector("#books-table tbody");
  bBody.innerHTML = "";
  for (const b of lseg.book_summary) {
    const row = bBody.insertRow();
    addCell(row, b.book);
    addCell(row, b.role, "note-cell");
    addCell(row, fmtNum(b.standalone_sharpe, true, 3), "num");
    addCell(row, fmtNum(b.oos_sharpe, true, 3), "num");
    addCell(row, fmtPct(b.mdd, true, 1), "num");
  }

  // Main 11-year summary table
  const sBody = document.querySelector("#summary-table tbody");
  sBody.innerHTML = "";
  for (const r of lseg.summary_table) {
    const row = sBody.insertRow();
    if (r.highlight) row.className = "highlight-row";
    const c0 = row.insertCell();
    c0.innerHTML = `<div>${r.label}</div><small>${r.desc}</small>`;
    addCell(row, fmtNum(r.sh_16_19, true, 2), "num");
    addCell(row, fmtNum(r.is_sharpe, true, 3), "num");
    addCell(row, fmtNum(r.oos_sharpe, true, 3), "num");
    addCell(row, fmtNum(r.full_sharpe, true, 3), "num");
    addCell(row, fmtNum(r.full_2x_sharpe, true, 3), "num");
    addCell(row, fmtPct(r.cagr), "num");
    addCell(row, r.vol.toFixed(2) + "%", "num");
    addCell(row, fmtPct(r.mdd, true, 1), "num");
  }

  // Options sleeves table
  const oBody = document.querySelector("#opt-sleeves-table tbody");
  oBody.innerHTML = "";
  for (const s of lseg.opt_sleeves) {
    const row = oBody.insertRow();
    addCell(row, s.sleeve);
    addCell(row, s.rule, "note-cell");
    addCell(row, String(s.trades), "num");
    addCell(row, s.win_rate_pct.toFixed(1) + "%", "num");
    addCell(row, fmtPct(s.cum_pnl_pct), "num");
    addCell(row, fmtNum(s.sharpe_1x, true, 2), "num");
    addCell(row, fmtNum(s.sharpe_2x, true, 2), "num");
  }

  const sc = lseg.stress_checks;
  document.getElementById("stress-note").textContent =
    `Robustness checks on the Futures Core: 1× cost (5 bps) Sharpe ${fmtNum(sc.futures_1x_sharpe, true, 3)}, 2× cost (10 bps) ${fmtNum(sc.futures_2x_sharpe, true, 3)}, ` +
    `3× cost (15 bps) ${fmtNum(sc.futures_3x_sharpe, true, 3)}, and 1-day execution delay (T+2) ${fmtNum(sc.futures_t2_sharpe, true, 3)}. ` +
    `Truncated-history causality check: max weight difference = ${sc.prefix_max_abs_diff.toFixed(6)}.`;

  // Yearly returns table
  const yBody = document.querySelector("#yearly-table tbody");
  yBody.innerHTML = "";
  for (const y of lseg.yearly) {
    const row = yBody.insertRow();
    addCell(row, String(y.year));
    addCell(row, fmtPct(y.ew_long), "num");
    addCell(row, fmtPct(y.futures_core), "num");
    addCell(row, fmtPct(y.options_pnl), "num");
    addCell(row, fmtPct(y.full_strategy), "num");
  }

  // Main 11-year equity curve chart
  const lc = lseg.curves;
  Plotly.newPlot(
    "lseg-equity-chart",
    [
      { name: `Full Strategy: Futures + 3-Rule Options (Sharpe ${fmtNum(fullRow.full_sharpe, true, 3)})`, x: lc.dates, y: lc.full_strategy, mode: "lines", line: { color: "#175c34", width: 2.7 } },
      { name: `Simplified 3-Book Futures Core (Sharpe ${fmtNum(futRow.full_sharpe, true, 3)})`, x: lc.dates, y: lc.futures_core, mode: "lines", line: { color: "#194e73", width: 2.0 } },
      { name: `Equal-Weight Long Basket (22 · Sharpe ${fmtNum(ewRow.full_sharpe, true, 3)})`, x: lc.dates, y: lc.ew_long, mode: "lines", line: { color: "#6c7a86", width: 1.7, dash: "dot" } },
      { name: "Original 63-Day Monthly Rule (22)", x: lc.dates, y: lc.naive_63d, mode: "lines", line: { color: "#b55239", width: 1.6, dash: "dash" } },
    ],
    {
      hovermode: "x unified",
      margin: { t: 24, r: 16, b: 42, l: 55 },
      yaxis: { title: "Growth of 100 (net of 1× costs)" },
      shapes: [{
        type: "rect", xref: "x", yref: "paper",
        x0: "2024-01-02", x1: lc.dates[lc.dates.length - 1], y0: 0, y1: 1,
        fillcolor: "rgba(25, 78, 115, 0.07)", line: { width: 0 },
      }],
      annotations: [{
        x: "2024-01-15", y: 1.0, xref: "x", yref: "paper",
        text: "Out-of-sample (2024–2026)", showarrow: false, xanchor: "left", font: { size: 11, color: "#194e73" },
      }],
      legend: { orientation: "h", y: -0.18 },
    },
    { responsive: true, displaylogo: false }
  );

  renderCandlestickInspector(lseg);
  renderLiveOptionsTable(lseg);
}

function renderOrderMeta(ord) {
  if (!ord) return;
  document.getElementById("orders-meta").textContent =
    `Next session: ${ord.next_session_date} · Weekly rebalance day: ${ord.weekly_rebalance_session ? "Yes" : "No (mid-week hold)"} · ` +
    `Gross ${ord.gross_exposure_pct.toFixed(1)}% · Net ${fmtPct(ord.net_exposure_pct, true, 1)} · Cash ${ord.cash_reserve_pct.toFixed(1)}%`;
}

// Resize hidden Plotly charts cleanly whenever a collapsible <details> section opens
document.addEventListener("toggle", (e) => {
  if (e.target.tagName === "DETAILS" && e.target.open) {
    e.target.querySelectorAll(".backtest-chart").forEach((el) => {
      if (window.Plotly && el.data) Plotly.Plots.resize(el);
    });
  }
}, true);

Promise.all([
  fetch("final-project/tracker.json").then((r) => { if (!r.ok) throw new Error("tracker.json failed"); return r.json(); }),
  fetch("final-project/lseg_study.json").then((r) => (r.ok ? r.json() : null)).catch(() => null),
  fetch("final-project/proposed_orders.json").then((r) => (r.ok ? r.json() : null)).catch(() => null),
])
  .then(([tracker, lseg, orders]) => {
    document.getElementById("asof").textContent =
      `Daily Yahoo tracker updated through ${tracker.as_of} (22 U.S. commodities · 5 sectors)` +
      (lseg ? ` · 11-year LSEG roll-adjusted futures & options study through ${lseg.as_of}.` : ".");
    renderKpiStrip(tracker, lseg);
    renderDailyTracker(tracker);
    if (lseg) renderLsegStudy(lseg, tracker);
    if (orders) renderOrderMeta(orders);
  })
  .catch(() => {
    document.getElementById("asof").textContent = "Data files could not be loaded right now.";
  });
