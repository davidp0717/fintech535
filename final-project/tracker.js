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
  const full = t.stats_full.upgraded;
  const wheelRow = lseg ? lseg.overlay_comparison[3] : null;
  const vtsRow = lseg ? lseg.overlay_comparison[4] : null;
  const ewRow = lseg ? lseg.ablation[0] : null;
  const cards = [
    {
      label: "Live 22-Market Exposure",
      value: `${t.gross_exposure_pct.toFixed(1)}% Gross`,
      sub: `Net ${fmtPct(t.net_exposure_pct, true, 1)} · Cash ${t.cash_reserve_pct.toFixed(1)}% · set ${t.rebalance}`,
    },
    {
      label: "LSEG 11Y Capstone Sharpe (16–26)",
      value: wheelRow ? fmtNum(wheelRow.full_16_26.sharpe, true, 3) : fmtNum(full.sharpe, true, 3),
      sub: wheelRow
        ? `CAGR ${fmtPct(wheelRow.full_16_26.cagr)} · @2× Sh ${fmtNum(wheelRow.full_2x_sharpe, true, 3)} · MDD ${fmtPct(wheelRow.full_16_26.mdd, true, 1)}`
        : `Yahoo 16–26 CAGR ${fmtPct(full.cagr)}`,
    },
    {
      label: "2016–19 Chop / Bear Sharpe",
      value: wheelRow ? fmtNum(wheelRow.sh_16_19, true, 2) : "—",
      sub: ewRow ? `vs EW Long ${fmtNum(ewRow.sh_16_19, true, 2)} & Old F11 −1.12` : "All-regime balanced core",
    },
    {
      label: "Untouched OOS Sharpe (24–26)",
      value: vtsRow ? fmtNum(vtsRow.oos_24_26_sharpe, true, 3) : "—",
      sub: wheelRow ? `VRP Wheel OOS ${fmtNum(wheelRow.oos_24_26_sharpe, true, 3)} (EW Long +0.655)` : "Roll-adjusted .BCOM*",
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
    addCell(row, String(s.neutral_count), "num");
    addCell(row, fmtPct(s.net_weight_pct, true, 1), "num");
    addCell(row, s.budget_pct.toFixed(0) + "%", "num");
  }

  const nLong = t.market_states.filter((m) => m.weight_pct > 0.5).length;
  const nShort = t.market_states.filter((m) => m.weight_pct < -0.5).length;
  const nNeutral = t.market_states.filter((m) => Math.abs(m.trend_score) <= 0.35).length;
  document.getElementById("positions").textContent =
    `Monthly set ${t.rebalance} · ${nLong} Long · ${nShort} Selective Short · ${nNeutral} Neutral Wheel Put candidates · Gross ${t.gross_exposure_pct.toFixed(1)}% (vol scale ${t.vol_scale_pct}%)`;

  if (t.average_hold != null) {
    document.getElementById("lifetime").textContent =
      `Observed 2016–${t.as_of.slice(0, 4)} sample average for an uninterrupted directional position across all 22 U.S. commodities is ${Math.round(t.average_hold)} trading days ` +
      `(compared with ${Math.round(t.naive_average_hold || 0)} trading days for the original monthly 63-session rule).`;
  }

  const sf = t.stats_full;
  document.getElementById("estimate").textContent =
    `Across all 22 U.S. commodities on the 11-year daily Yahoo Finance tracker (${t.start} to ${t.as_of}), the carry-free daily proxy (equal 1/3 Base + 1/3 Skewness + 1/3 12M Value, 5-sector equal risk budget, 1.0× unlevered, 10% vol-cap) ` +
    `earned ${fmtPct(sf.upgraded.cagr)} CAGR (Sharpe ${fmtNum(sf.upgraded.sharpe, true, 3)} at 1× cost; ${fmtNum(sf.upgraded_2x.sharpe, true, 3)} at 2× cost; turnover ${sf.upgraded.turn.toFixed(1)}×/yr) with MaxDD ${fmtPct(sf.upgraded.mdd, true, 1)} ` +
    `— versus ${fmtPct(sf.naive_63d.cagr)} CAGR (Sharpe ${fmtNum(sf.naive_63d.sharpe, true, 3)}, MaxDD ${fmtPct(sf.naive_63d.mdd, true, 1)}) for the naive 63d monthly rule and MaxDD ${fmtPct(sf.ew_long.mdd, true, 1)} for equal-weight long.`;

  const tbody = document.querySelector("#state-table tbody");
  tbody.innerHTML = "";
  for (const m of t.market_states) {
    const row = tbody.insertRow();
    addCell(row, m.market);
    addCell(row, m.sector);
    addCell(row, fmtPct(m.ret_3m, true, 1), "num");
    addCell(row, fmtPct(m.ret_12m, true, 1), "num");
    addCell(row, fmtNum(m.skew_1y, true, 2), "num");
    addCell(row, fmtNum(m.factor_score, true, 2), "num");
    addCell(row, fmtNum(m.trend_score, true, 2), "num");
    addCell(row, m.rv20.toFixed(1) + "%", "num");
    const regCell = row.insertCell();
    let badgeClass = "badge badge-cash";
    if (m.phase === "LONG_CORE_CC") badgeClass = "badge badge-long";
    else if (m.phase === "NEUTRAL_WHEEL_PUT") badgeClass = "badge badge-put";
    else if (m.phase === "SELECTIVE_SHORT") badgeClass = "badge badge-warn";
    regCell.innerHTML = `<span class="${badgeClass}">${m.regime}</span>`;
    addCell(row, fmtPct(m.weight_pct, true, 1), "num");
    addCell(row, m.cc_status);
  }

  const hurdlesBody = document.getElementById("hurdles");
  hurdlesBody.innerHTML = "";
  for (const opt of t.options) {
    const row = hurdlesBody.insertRow();
    addCell(row, opt.market);
    addCell(row, String(opt.months), "num");
    addCell(row, opt.hurdle == null ? "—" : opt.hurdle.toFixed(2) + "%", "num");
    addCell(row, opt.hurdle_20d == null ? "—" : `${opt.hurdle_20d.toFixed(2)}% (+${opt.avg_otm_20d.toFixed(1)}%)`, "num");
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
    "equity-chart",
    [
      { name: "Daily 22-Mkt Equal-Factor Core (Yahoo, 1.0×, 10% vc)", x: c.dates, y: c.upgraded, mode: "lines", line: { color: "#194e73", width: 2.6 } },
      { name: "Equal-weight long basket (22)", x: c.dates, y: c.ew_long, mode: "lines", line: { color: "#6c7a86", width: 1.8, dash: "dot" } },
      { name: "Original naive 63d monthly (22, net)", x: c.dates, y: c.naive_63d, mode: "lines", line: { color: "#b55239", width: 1.8, dash: "dash" } },
    ],
    {
      hovermode: "x unified",
      margin: { t: 16, r: 16, b: 40, l: 55 },
      yaxis: { title: "Growth of 100 (net, 2016–present)" },
      legend: { orientation: "h", y: -0.18 },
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
        { type: "scatter", mode: "lines", name: "63d MA", x: d.dates, y: d.ma63, line: { color: "#194e73", width: 1.8, dash: "dot" } },
        { type: "scatter", mode: "lines", name: "126d MA", x: d.dates, y: d.ma126, line: { color: "#b55239", width: 1.8, dash: "dash" } },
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

function renderLsegStudy(lseg) {
  document.getElementById("lseg-asof").textContent = "as of " + lseg.as_of;
  if (lseg.live_option_quotes && lseg.live_option_quotes.length) {
    document.getElementById("live-opt-date").textContent = lseg.live_option_quotes[0].quote_date;
  }

  const rja = lseg.roll_jump_audit;
  document.getElementById("roll-audit-note").innerHTML =
    `<strong>Two key governance discoveries across 11 years (2016–2026):</strong> (1) Testing Term-Structure Carry on raw unadjusted continuous futures (<code>c2</code>) gave a misleading Sharpe of <strong>${fmtNum(rja.unadjusted_c2_carry_sharpe, true, 3)}</strong> because backwardated curves drop artificially on roll days; switching to true roll-adjusted LSEG Bloomberg Commodity Excess-Return subindices (<code>.BCOM*</code>) flipped Pure Carry to <strong>${fmtNum(rja.roll_adjusted_bcom_carry_sharpe, true, 3)}</strong>. (2) Extending back to <strong>2016</strong> caught a severe <code>2016–2019</code> whipsaw (<strong>−1.12</strong> Sharpe) in fast weekly trend switching—solved cleanly with zero parameter tuning by equal-weighting four published pillars (<strong>25% Base + 25% Carry + 25% Skewness + 25% Value</strong>) across five equal-budget sectors.`;

  renderCandlestickInspector(lseg);
  renderLiveOptionsTable(lseg);

  const abBody = document.querySelector("#ablation-table tbody");
  abBody.innerHTML = "";
  lseg.ablation.forEach((step, idx) => {
    const row = abBody.insertRow();
    if (idx === lseg.ablation.length - 1) row.className = "highlight-row";
    const nameCell = row.insertCell();
    nameCell.innerHTML = `${step.label}<small>${step.desc}</small>`;
    addCell(row, fmtNum(step.sh_16_19, true, 2), "num");
    addCell(row, fmtNum(step.is_16_23.sharpe, true, 3), "num");
    addCell(row, fmtNum(step.oos_24_26.sharpe, true, 3), "num");
    addCell(row, fmtNum(step.oos_2x_sharpe, true, 3), "num");
    addCell(row, fmtPct(step.full_16_26.cagr), "num");
    addCell(row, step.full_16_26.vol.toFixed(1) + "%", "num");
    addCell(row, fmtNum(step.full_16_26.sharpe, true, 3), "num");
    addCell(row, fmtPct(step.full_16_26.mdd, true, 1), "num");
    addCell(row, step.full_16_26.turn.toFixed(1) + "×", "num");
  });

  const g = lseg.governance;
  document.getElementById("gov-summary").textContent =
    `Prefix-invariance check at ${g.prefix_invariance_cutoff}: max weight difference ${g.prefix_max_abs_diff.toFixed(6)} (${g.prefix_pass ? "PASS · zero look-ahead" : "CHECK"}). ` +
    `Cost stress (Full 2016–2026): 1× (5 bps) Sharpe ${fmtNum(g.cost_1x.sharpe, true, 3)}, 2× (10 bps) ${fmtNum(g.cost_2x.sharpe, true, 3)}, 3× (15 bps) ${fmtNum(g.cost_3x.sharpe, true, 3)}. ` +
    `Execution delay (+1 extra trading day, T+2): Full Sharpe ${fmtNum(g.delay_t2.sharpe, true, 3)} (OOS 2024–2026: ${fmtNum(g.delay_t2_oos_sharpe, true, 3)}).`;

  const attrBody = document.querySelector("#attr-table tbody");
  attrBody.innerHTML = "";
  for (const a of (g.sector_attribution || [])) {
    const row = attrBody.insertRow();
    addCell(row, a.sector);
    addCell(row, String(a.products), "num");
    addCell(row, fmtPct(a.ann_contrib_pct) + "/yr", "num");
    addCell(row, a.avg_weight_pct.toFixed(1) + "%", "num");
  }

  const yrBody = document.querySelector("#yearly-table tbody");
  yrBody.innerHTML = "";
  for (const y of lseg.yearly) {
    const row = yrBody.insertRow();
    addCell(row, String(y.year));
    addCell(row, fmtPct(y.ew_long), "num");
    addCell(row, fmtPct(y.old_f11), "num");
    addCell(row, fmtPct(y.upgraded_core), "num");
    addCell(row, fmtPct(y.capstone_wheel), "num");
  }

  const ovBody = document.querySelector("#overlay-table tbody");
  ovBody.innerHTML = "";
  lseg.overlay_comparison.forEach((o) => {
    const row = ovBody.insertRow();
    if (o.verdict === "Primary") row.className = "highlight-row";
    const nameCell = row.insertCell();
    nameCell.innerHTML = `${o.label}<small>${o.note || ""}</small>`;
    const vCell = row.insertCell();
    let bCls = "badge badge-cash";
    if (o.verdict === "Primary" || o.verdict === "Validated") bCls = "badge badge-long";
    else if (o.verdict === "Best OOS") bCls = "badge badge-put";
    else if (o.verdict === "Falsified") bCls = "badge badge-fail";
    vCell.innerHTML = `<span class="${bCls}">${o.verdict}</span>`;
    addCell(row, String(o.trades), "num");
    addCell(row, o.stand_sharpe == null ? "—" : fmtNum(o.stand_sharpe, true, 2), "num");
    addCell(row, fmtPct(o.full_16_26.cagr), "num");
    addCell(row, o.full_16_26.vol.toFixed(2) + "%", "num");
    addCell(row, fmtNum(o.full_16_26.sharpe, true, 3), "num");
    addCell(row, fmtNum(o.full_2x_sharpe, true, 3), "num");
    addCell(row, fmtNum(o.is_16_23_sharpe, true, 3), "num");
    addCell(row, fmtNum(o.oos_24_26_sharpe, true, 3), "num");
    addCell(row, fmtPct(o.full_16_26.mdd, true, 1), "num");
  });

  const wp = lseg.wheel_put_summary;
  const wheelRow = lseg.overlay_comparison[3];
  const vtsRow = lseg.overlay_comparison[4];
  const futRow = lseg.overlay_comparison[0];
  document.getElementById("wheel-put-note").innerHTML =
    `<strong>11-year VRP Wheel impact (2016–2026 across 10→17 CME/ICE IV markets):</strong> ` +
    `Assignment 2’s <strong>VRP 20Δ Covered Call</strong> (495 trades) lifts Sharpe from ${fmtNum(futRow.full_16_26.sharpe, true, 3)} → <strong>${fmtNum(lseg.overlay_comparison[1].full_16_26.sharpe, true, 3)}</strong> while trimming volatility and drawdown; ` +
    `Assignment 4’s <strong>Neutral-Regime Wheel Put</strong> achieved an <strong>${wp.win_rate_pct}% win rate</strong> across ${wp.trades} trades (${fmtPct(wp.avg_net_1x_pct)}/trade net, standalone Sharpe <strong>+${wp.standalone_sharpe.toFixed(2)}</strong> at 1× and <strong>+${wp.standalone_2x_sharpe.toFixed(2)}</strong> at 2×). ` +
    `Combined, the <strong>Capstone VRP Commodity Wheel</strong> reaches <strong>${fmtPct(wheelRow.full_16_26.cagr)} CAGR</strong>, Sharpe <strong>${fmtNum(wheelRow.full_16_26.sharpe, true, 3)}</strong> (<code>@2×</code> ${fmtNum(wheelRow.full_2x_sharpe, true, 3)}, <code>16–19</code> ${fmtNum(wheelRow.sh_16_19, true, 2)}, <code>OOS</code> ${fmtNum(wheelRow.oos_24_26_sharpe, true, 3)}), and MaxDD <strong>${fmtPct(wheelRow.full_16_26.mdd, true, 1)}</strong>; adding <code>V7.9</code>’s <strong>V3_VTS filter</strong> pushes OOS Sharpe to <strong>${fmtNum(vtsRow.oos_24_26_sharpe, true, 3)}</strong>.`;

  const decBody = document.querySelector("#decisions-table tbody");
  decBody.innerHTML = "";
  for (const d of (lseg.recent_option_decisions || [])) {
    const row = decBody.insertRow();
    addCell(row, d.date);
    addCell(row, d.expiry);
    addCell(row, d.market);
    addCell(row, d.sleeve);
    const decCell = row.insertCell();
    decCell.innerHTML = d.decision === "BOOKED"
      ? '<span class="badge badge-long">BOOKED</span>'
      : '<span class="badge badge-cash">SKIPPED</span>';
    addCell(row, d.strike_otm, "num");
    addCell(row, fmtPct(d.vrp, true, 1), "num");
    addCell(row, d.prem_pct == null ? "—" : d.prem_pct.toFixed(2) + "%", "num");
    addCell(row, d.net_pct == null ? "—" : fmtPct(d.net_pct, true, 2), "num");
    addCell(row, d.outcome, "note-cell");
  }

  const vrpBody = document.querySelector("#vrp-table tbody");
  vrpBody.innerHTML = "";
  for (const v of lseg.market_vrp) {
    const row = vrpBody.insertRow();
    addCell(row, `${v.market} (${v.iv_start})`);
    addCell(row, v.mean_iv.toFixed(1) + "%", "num");
    addCell(row, v.mean_rv20.toFixed(1) + "%", "num");
    addCell(row, fmtPct(v.mean_vrp, true, 1), "num");
    addCell(row, `${v.cc_trades} / ${v.put_trades}`, "num");
  }

  const lc = lseg.lseg_curves;
  Plotly.newPlot(
    "lseg-overlay-chart",
    [
      { name: "Capstone: U7e Equal-Factor + VRP Wheel (Sh +0.896, MDD −10.8%)", x: lc.dates, y: lc.upgraded_capstone_wheel, mode: "lines", line: { color: "#175c34", width: 2.7 } },
      { name: "Capstone + V3_VTS Vol-Term Filter (Best OOS +1.011)", x: lc.dates, y: lc.upgraded_vts_wheel, mode: "lines", line: { color: "#0b7285", width: 1.9, dash: "dashdot" } },
      { name: "U7e Futures Core Only (Equal 25%×4, Sh +0.804)", x: lc.dates, y: lc.upgraded_futures, mode: "lines", line: { color: "#194e73", width: 1.9 } },
      { name: "Equal-weight long basket (22, Sh +0.460, MDD −37.1%)", x: lc.dates, y: lc.ew_long, mode: "lines", line: { color: "#6c7a86", width: 1.5, dash: "dot" } },
      { name: "Prior Weekly F11 (whipsaws 2016–19)", x: lc.dates, y: lc.old_f11, mode: "lines", line: { color: "#c97a16", width: 1.5, dash: "longdash" } },
      { name: "Naive 63d monthly rule (22, Sh −0.180)", x: lc.dates, y: lc.naive_63d, mode: "lines", line: { color: "#b55239", width: 1.4, dash: "dash" } },
    ],
    {
      hovermode: "x unified",
      margin: { t: 16, r: 16, b: 40, l: 55 },
      yaxis: { title: "Growth of 100 (net, 2016–2026 .BCOM* + IV)" },
      legend: { orientation: "h", y: -0.24 },
    },
    { responsive: true, displaylogo: false }
  );
}

function renderProposedOrders(sheet) {
  if (!sheet) return;
  document.getElementById("orders-meta").textContent =
    `Generated from ${sheet.as_of} closes for next session ${sheet.next_session_date} · ` +
    `${sheet.universe_size} U.S. commodities · Monthly rebalance session: ${sheet.monthly_rebalance_session ? "YES (1st session)" : "NO (mid-month hold)"} · ` +
    `Data validation: ${sheet.data_ok ? "PASS" : "FAIL"}`;

  const tbody = document.querySelector("#orders-table tbody");
  tbody.innerHTML = "";
  for (const o of sheet.orders) {
    const row = tbody.insertRow();
    addCell(row, o.order_id);
    addCell(row, o.market);
    addCell(row, o.sector);
    addCell(row, o.phase);
    const actCell = row.insertCell();
    let cls = "badge badge-cash";
    if (o.futures_action.includes("LONG") || o.futures_action.startsWith("BUY") || o.futures_action === "REBAL_ADD") cls = "badge badge-long";
    else if (o.futures_action.includes("SHORT") || o.futures_action.startsWith("SELL") || o.futures_action === "REBAL_TRIM") cls = "badge badge-warn";
    actCell.innerHTML = `<span class="${cls}">${o.futures_action}</span>`;
    addCell(row, `${fmtPct(o.current_weight_pct, true, 1)} → ${fmtPct(o.signal_weight_pct, true, 1)}`, "num");
    addCell(row, fmtNum(o.limit_ref, false, o.limit_ref < 20 ? 3 : 2), "num");
    const noteCell = row.insertCell();
    noteCell.className = "note-cell";
    noteCell.innerHTML = `${o.option_overlay}<small>${o.reason}</small>`;
  }
  document.getElementById("orders-json").textContent = JSON.stringify(sheet, null, 2);
}

async function loadFinalProject() {
  const status = document.getElementById("asof");
  try {
    const [tRes, lRes, oRes] = await Promise.all([
      fetch("final-project/tracker.json", { cache: "no-cache" }),
      fetch("final-project/lseg_study.json", { cache: "no-cache" }),
      fetch("final-project/proposed_orders.json", { cache: "no-cache" }),
    ]);
    if (!tRes.ok) throw new Error("Daily tracker unavailable");
    const tracker = await tRes.json();
    const lseg = lRes.ok ? await lRes.json() : null;
    const orders = oRes.ok ? await oRes.json() : null;

    status.textContent =
      `Daily 22-commodity tracker & orders (Yahoo, 2016–present) as of ${tracker.as_of}` +
      (lseg ? ` · LSEG 11-year roll-adjusted .BCOM* & 17-market CME/ICE options verified through ${lseg.as_of}` : "");

    renderKpiStrip(tracker, lseg);
    renderDailyTracker(tracker);
    if (lseg) renderLsegStudy(lseg);
    if (orders) renderProposedOrders(orders);
  } catch (err) {
    status.textContent = "Unable to load the daily tracker. Check the refresh history below.";
  }
}

loadFinalProject();
