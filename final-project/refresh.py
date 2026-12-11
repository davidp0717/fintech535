"""Update the daily 11-year (2016-present) 22-commodity U.S. capstone tracker (`tracker.json`) and
proposed next-session order sheet (`proposed_orders.json`) using completed daily closes from Yahoo Finance.

Covers all 5 major U.S. exchange-traded commodity sectors (22 liquid CME/COMEX/NYMEX/CBOT/ICE products):
  - Metals (4): Gold, Silver, Copper, Platinum
  - Energy (4): WTI crude, Natural gas, RBOB gasoline, Heating oil
  - Grains & Oilseeds (6): Corn, Soybeans, Chicago wheat, KC wheat, Soybean oil, Soybean meal
  - Softs (5): Sugar, Coffee, Cocoa, Cotton, Orange juice
  - Livestock (3): Live cattle, Feeder cattle, Lean hogs

Daily Yahoo proxy for the Capstone U7e core:
  - Equal 1/3 Base Risk-Parity + 1/3 Return Skewness (FP 2018) + 1/3 12M Value (AMP 2013), clipped [-0.50, +1.00]
  - True 5-Sector Equal Risk Budget (20% each), unlevered 1.0x max gross, monthly rebalance + 20% deadband, 10% vol-cap
  - Runs automatically every weekday on GitHub Actions with zero private credentials.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

UNIVERSE = [
    # Metals (4)
    ("Gold", "Metals", "GC=F", "GC"),
    ("Silver", "Metals", "SI=F", "SI"),
    ("Copper", "Metals", "HG=F", "HG"),
    ("Platinum", "Metals", "PL=F", "PL"),
    # Energy (4)
    ("WTI crude", "Energy", "CL=F", "CL"),
    ("Natural gas", "Energy", "NG=F", "NG"),
    ("RBOB gasoline", "Energy", "RB=F", "RB"),
    ("Heating oil", "Energy", "HO=F", "HO"),
    # Grains & Oilseeds (6)
    ("Corn", "Grains", "ZC=F", "ZC"),
    ("Soybeans", "Grains", "ZS=F", "ZS"),
    ("Chicago wheat", "Grains", "ZW=F", "ZW"),
    ("KC wheat", "Grains", "KE=F", "KE"),
    ("Soybean oil", "Grains", "ZL=F", "ZL"),
    ("Soybean meal", "Grains", "ZM=F", "ZM"),
    # Softs (5)
    ("Sugar", "Softs", "SB=F", "SB"),
    ("Coffee", "Softs", "KC=F", "KC"),
    ("Cocoa", "Softs", "CC=F", "CC"),
    ("Cotton", "Softs", "CT=F", "CT"),
    ("Orange juice", "Softs", "OJ=F", "OJ"),
    # Livestock (3)
    ("Live cattle", "Livestock", "LE=F", "LE"),
    ("Feeder cattle", "Livestock", "GF=F", "GF"),
    ("Lean hogs", "Livestock", "HE=F", "HE"),
]

MARKETS = {m: y for m, _, y, _ in UNIVERSE}
SECTORS = {m: s for m, s, _, _ in UNIVERSE}
ROOTS = {m: r for m, _, _, r in UNIVERSE}
SECTOR_ORDER = ["Metals", "Energy", "Grains", "Softs", "Livestock"]
VOL_INDICES = {"Gold": "^GVZ", "WTI crude": "^OVX"}

COST = 0.0005          # 5 bps per one-way change in notional
MAX_GROSS = 1.00       # strictly unlevered 1.0x max gross notional
TARGET_VOL = 0.10      # causal 10% annualized portfolio volatility cap
DEADBAND = 0.20        # 20% same-side rebalance deadband (H1)
SCALE_K = 2.0          # fills unlevered 1.0x budget across 5 equal sectors
START_EPOCH = 1412121600  # 2014-10-01T00:00:00Z (>252 sessions warm-up before 2016-01-04)
EVAL_START = "2016-01-04"
OOS_START = "2024-01-02"
SITE_START = "2022-04-01"
NY = ZoneInfo("America/New_York")


def next_weekday(d: date) -> date:
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def history(symbol: str, now: datetime, period1: int = START_EPOCH, allow_stale: bool = False) -> pd.Series:
    period2 = int(now.timestamp()) + 86400
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?period1={period1}&period2={period2}&interval=1d"
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as response:
        data = json.load(response)["chart"]["result"][0]
    dates = (
        pd.to_datetime(data["timestamp"], unit="s", utc=True)
        .tz_convert(data["meta"]["exchangeTimezoneName"])
        .normalize()
        .tz_localize(None)
    )
    series = pd.Series(data["indicators"]["quote"][0]["close"], index=dates, dtype=float)
    cutoff = now.date() if now.hour >= 19 else now.date() - timedelta(days=1)
    series = series.loc[series.index.date <= cutoff].dropna().sort_index()
    series = series[~series.index.duplicated(keep="last")]
    if series.empty or (not allow_stale and (cutoff - series.index[-1].date()).days > 7):
        raise ValueError(f"Invalid or stale history for {symbol}")
    return series


def perf_summary(r: pd.Series, turn: pd.Series | None = None) -> dict:
    r = r.dropna()
    ann_ret = float(r.mean() * 252.0)
    ann_vol = float(r.std(ddof=1) * math.sqrt(252.0))
    sharpe = ann_ret / ann_vol if ann_vol > 1e-9 else 0.0
    eq = (1.0 + r).cumprod()
    cagr = float(eq.iloc[-1] ** (252.0 / len(r)) - 1.0)
    mdd = float((eq / eq.cummax() - 1.0).min())
    t_ann = float(turn.reindex(r.index).fillna(0.0).mean() * 252.0) if turn is not None else 0.0
    return {
        "cagr": round(100.0 * cagr, 2),
        "ann_ret": round(100.0 * ann_ret, 2),
        "vol": round(100.0 * ann_vol, 2),
        "sharpe": round(sharpe, 3),
        "mdd": round(100.0 * mdd, 2),
        "turn": round(t_ann, 2),
    }


def average_hold_days(weights: pd.DataFrame) -> float | None:
    durations: list[int] = []
    for market in weights.columns:
        held = np.sign(weights[market])
        groups = held.ne(held.shift()).cumsum()
        finished = held[groups < groups.iloc[-1]]
        durations.extend(finished[finished != 0].groupby(groups).size().tolist())
    return float(sum(durations) / len(durations)) if durations else None


def rebal_with_deadband(w_tgt: pd.DataFrame, freq: str = "M", deadband: float = DEADBAND) -> tuple[pd.DataFrame, pd.Series]:
    idx = w_tgt.index
    if freq == "M":
        mask = ~idx.to_period("M").duplicated()
    else:
        iso = idx.isocalendar()
        wk = iso.year.astype(str) + "-" + iso.week.astype(str)
        mask = ~pd.Series(wk.values, index=idx).duplicated()
    mask_arr = np.asarray(mask, dtype=bool)
    out = np.zeros_like(w_tgt.values)
    cur = np.zeros(w_tgt.shape[1])
    vals = w_tgt.values
    for i in range(len(idx)):
        if mask_arr[i]:
            tv = vals[i]
            for j in range(len(cur)):
                if deadband <= 0.0 or np.sign(tv[j]) != np.sign(cur[j]) or abs(tv[j]) < 1e-9:
                    cur[j] = tv[j]
                elif abs(tv[j] - cur[j]) / max(abs(cur[j]), abs(tv[j]), 1e-9) >= deadband:
                    cur[j] = tv[j]
        out[i] = cur
    return pd.DataFrame(out, index=idx, columns=w_tgt.columns), pd.Series(mask_arr, index=idx)


def main() -> None:
    now = datetime.now(NY)
    raw = pd.concat({m: history(s, now) for m, s in MARKETS.items()}, axis=1).sort_index()
    prices = raw.loc[raw.index >= "2014-10-01"].ffill(limit=3).dropna()
    if (prices.tail(500) <= 0).any().any():
        raise ValueError("Non-positive recent commodity close observed")
    clean_px = prices.where(prices > 0).ffill()

    rets = prices.pct_change().where((prices > 0) & (prices.shift(1) > 0), 0.0).fillna(0.0).clip(-0.30, 0.30)
    rets_lag = rets.shift(1).fillna(0.0)
    vol20 = (rets_lag.rolling(20, min_periods=15).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)
    vol60 = (rets_lag.rolling(60, min_periods=30).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)

    live_iv = {}
    for m, vsym in VOL_INDICES.items():
        try:
            vs = history(vsym, now, allow_stale=True)
            live_iv[m] = round(float(vs.iloc[-1]), 1)
        except Exception:
            live_iv[m] = None

    # --- 1. Daily Yahoo 22-Commodity Capstone Core (Equal 1/3 Base + 1/3 Skewness + 1/3 12M Value, 5-Sector Equal Budget, 1.0x, 10% Vol Cap) ---
    skew_xs = -((rets_lag.rolling(252, min_periods=180).skew().fillna(0.0).rank(axis=1, pct=True) - 0.5) * 2.0)
    val_xs = -((clean_px.pct_change(252).shift(1) / vol60).rank(axis=1, pct=True) - 0.5) * 2.0
    comp_sig = ((1.0 / 3.0) + (1.0 / 3.0) * skew_xs + (1.0 / 3.0) * val_xs.fillna(0.0)).clip(-0.50, 1.0)

    w_raw = pd.DataFrame(0.0, index=prices.index, columns=prices.columns)
    for sec in SECTOR_ORDER:
        cols = [m for m in MARKETS if SECTORS[m] == sec]
        sub = comp_sig[cols] / vol60[cols]
        full_sec = (1.0 / vol60[cols]).sum(axis=1).replace(0, np.nan)
        w_raw[cols] = (sub.div(full_sec, axis=0) * (1.0 / len(SECTOR_ORDER))).fillna(0.0)
    w_raw = w_raw * SCALE_K
    w_tgt = w_raw.mul((MAX_GROSS / w_raw.abs().sum(axis=1)).clip(upper=1.0), axis=0).fillna(0.0)
    w_reb, mo_mask = rebal_with_deadband(w_tgt, freq="M", deadband=DEADBAND)
    raw_r = (w_reb.shift(1) * rets).sum(axis=1)
    pvol = (raw_r.rolling(20, min_periods=15).std() * math.sqrt(252.0)).shift(1).fillna(TARGET_VOL)
    pvol_scale = (TARGET_VOL / pvol).clip(upper=1.0)
    w_upgraded = w_reb.mul(pvol_scale, axis=0)

    # Trend score for Neutral Wheel Put regime tagging & daily dashboard
    r21_raw = clean_px.pct_change(21)
    r63_raw = clean_px.pct_change(63)
    r126_raw = clean_px.pct_change(126)
    r252_raw = clean_px.pct_change(252)

    def sz(r_k: pd.DataFrame, k: int) -> pd.DataFrame:
        th = 0.25 * vol20 * math.sqrt(k / 252.0)
        return (r_k > th).astype(float) - (r_k < -th).astype(float)

    t3h = (sz(r63_raw.shift(1), 63) + sz(r126_raw.shift(1), 126) + sz(r252_raw.shift(1), 252)) / 3.0

    # --- 2. Benchmarks across all 22 U.S. commodities ---
    naive_sig = (r63_raw.shift(1) > 0).astype(float) - (r63_raw.shift(1) < 0).astype(float)
    w_naive, _ = rebal_with_deadband(naive_sig / len(MARKETS), freq="M", deadband=0.0)
    w_ew = pd.DataFrame(1.0 / len(MARKETS), index=prices.index, columns=prices.columns)

    def run_pnl(w: pd.DataFrame, cost: float):
        gross = (w.shift(1) * rets).sum(axis=1)
        turn = w.diff().fillna(w.iloc[0]).abs().sum(axis=1)
        return gross, gross - cost * turn, turn

    _, up_net, up_turn = run_pnl(w_upgraded, COST)
    _, up_net_2x, _ = run_pnl(w_upgraded, 2.0 * COST)
    _, nv_net, nv_turn = run_pnl(w_naive, COST)
    _, ew_net, _ = run_pnl(w_ew, 0.0)

    up_sub, up2_sub = up_net.loc[EVAL_START:], up_net_2x.loc[EVAL_START:]
    nv_sub, ew_sub = nv_net.loc[EVAL_START:], ew_net.loc[EVAL_START:]
    up_site, nv_site, ew_site = up_net.loc[SITE_START:], nv_net.loc[SITE_START:], ew_net.loc[SITE_START:]

    # Daily chart data (last 252 sessions): 5 Sector averages + individual commodities
    days = r63_raw.dropna().tail(252)
    sector_momentum = {}
    for sec in SECTOR_ORDER:
        cols = [m for m in MARKETS if SECTORS[m] == sec]
        sector_momentum[sec] = (days[cols].mean(axis=1) * 100.0).round(2).tolist()

    curve_idx = up_sub.index[::5]
    if up_sub.index[-1] not in curve_idx:
        curve_idx = curve_idx.append(pd.DatetimeIndex([up_sub.index[-1]]))
    eq_up = (1.0 + up_sub).cumprod().reindex(curve_idx) * 100.0
    eq_nv = (1.0 + nv_sub).cumprod().reindex(curve_idx) * 100.0
    eq_ew = (1.0 + ew_sub).cumprod().reindex(curve_idx) * 100.0

    # Futures-only covered-call hurdles (2016-present)
    rebal_idx = prices.loc[EVAL_START:].index
    mo_dates = rebal_idx[~rebal_idx.to_period("M").duplicated()]
    entries = clean_px.loc[mo_dates]
    forward = entries.shift(-1).div(entries).sub(1.0)
    option_rows = []
    for market in MARKETS:
        long_months = forward.loc[w_upgraded.loc[mo_dates, market] > 0.012, market].dropna()
        rv_e = vol20.loc[long_months.index, market]
        otm_20d = (0.85 * rv_e / math.sqrt(12.0)).clip(lower=0.04, upper=0.14)
        h_5 = (long_months - 0.05).clip(lower=0.0)
        h_20d = (long_months - otm_20d).clip(lower=0.0)
        option_rows.append({
            "market": market, "sector": SECTORS[market], "months": int(len(long_months)),
            "hurdle": round(100.0 * float(h_5.mean() + 0.001), 2) if len(long_months) else None,
            "hurdle_20d": round(100.0 * float(h_20d.mean() + 0.001), 2) if len(long_months) else None,
            "avg_otm_20d": round(100.0 * float(otm_20d.mean()), 1) if len(long_months) else None,
        })

    # Live per-market states & 22-product next-session proposed order tickets
    last_dt = prices.index[-1]
    as_of_date = last_dt.date()
    next_sess = next_weekday(as_of_date)
    is_next_month_first = (next_sess.month != as_of_date.month)
    last_mo_rebal = str(w_upgraded.index[mo_mask][-1].date())

    live_rv20 = (rets.rolling(20, min_periods=15).std() * math.sqrt(252.0)).iloc[-1].clip(lower=0.08, upper=1.40)
    live_rv60 = (rets.rolling(60, min_periods=30).std() * math.sqrt(252.0)).iloc[-1].clip(lower=0.08, upper=1.40)
    live_skew_raw = rets.rolling(252, min_periods=180).skew().iloc[-1].fillna(0.0)
    live_skew_xs = -((live_skew_raw.rank(pct=True) - 0.5) * 2.0)
    live_val_xs = -((r252_raw.iloc[-1] / live_rv60).rank(pct=True) - 0.5) * 2.0
    live_comp = ((1.0 / 3.0) + (1.0 / 3.0) * live_skew_xs + (1.0 / 3.0) * live_val_xs.fillna(0.0)).clip(-0.50, 1.0)

    live_w_raw = {}
    for sec in SECTOR_ORDER:
        cols = [m for m in MARKETS if SECTORS[m] == sec]
        fs = sum(1.0 / float(live_rv60[m]) for m in cols)
        for m in cols:
            live_w_raw[m] = ((float(live_comp[m]) / float(live_rv60[m])) / fs) * (1.0 / len(SECTOR_ORDER)) * SCALE_K
    tg_l = sum(abs(v) for v in live_w_raw.values())
    if tg_l > MAX_GROSS:
        for m in live_w_raw:
            live_w_raw[m] *= MAX_GROSS / tg_l
    live_vol_scale = float(pvol_scale.iloc[-1])
    for m in live_w_raw:
        live_w_raw[m] *= live_vol_scale

    live_t3 = {}
    for m in MARKETS:
        rv = float(live_rv20[m])
        votes = sum(
            (1 if float(r_s.loc[last_dt, m]) > 0.25 * rv * math.sqrt(k / 252.0)
             else (-1 if float(r_s.loc[last_dt, m]) < -0.25 * rv * math.sqrt(k / 252.0) else 0))
            for r_s, k in ((r63_raw, 63), (r126_raw, 126), (r252_raw, 252))
        )
        live_t3[m] = votes / 3.0

    market_states = []
    proposed_orders = []
    for m in MARKETS:
        r3 = float(r63_raw.loc[last_dt, m])
        r12 = float(r252_raw.loc[last_dt, m])
        rv = float(live_rv20[m])
        sk_raw = float(live_skew_raw[m])
        sc = float(live_comp[m])
        t_sc = live_t3[m]
        held_w = float(w_upgraded.loc[last_dt, m])
        next_w = float(live_w_raw[m])
        close_px = round(float(prices.loc[last_dt, m]), 3 if float(prices.loc[last_dt, m]) < 20 else 2)
        iv_now = live_iv.get(m)
        vrp_now = round(iv_now - 100.0 * rv, 1) if iv_now is not None else None

        is_neutral = abs(t_sc) <= 0.35
        if held_w > 0.012:
            regime = "Long Core + CC" + (" / Put" if is_neutral else "")
            phase = "LONG_CORE_CC"
            if vrp_now is None:
                opt_action = "Check LSEG IV (20Δ Call" + (" + Neutral Put" if is_neutral else "") + " if VRP ≥ +2%)"
            elif vrp_now >= 2.0:
                opt_action = f"Write ~20Δ Call (VRP {vrp_now:+.1f}%)" + (" + Neutral Put" if is_neutral else "")
            else:
                opt_action = f"Skip Call (VRP {vrp_now:+.1f}% < +2%)"
        elif held_w < -0.005:
            regime = "Selective Short"
            phase = "SELECTIVE_SHORT"
            opt_action = "Skip short puts (bear/lottery short)"
        elif is_neutral:
            regime = "Neutral (Wheel Put)"
            phase = "NEUTRAL_WHEEL_PUT"
            if vrp_now is None:
                opt_action = "Wheel Phase 1: Check LSEG IV (20Δ Put if VRP ≥ +2%)"
            elif vrp_now >= 2.0:
                opt_action = f"Wheel Phase 1: Write ~20Δ Put (VRP {vrp_now:+.1f}%)"
            else:
                opt_action = f"Skip Put (VRP {vrp_now:+.1f}% < +2%)"
        else:
            regime = "Flat (Cash)"
            phase = "FLAT_CASH"
            opt_action = "Skip options (cash reserve)"

        market_states.append({
            "market": m, "sector": SECTORS[m], "symbol": MARKETS[m], "close": close_px,
            "ret_3m": round(100.0 * r3, 1), "ret_12m": round(100.0 * r12, 1),
            "skew_1y": round(sk_raw, 2), "factor_score": round(sc, 2),
            "trend_score": round(t_sc, 2), "rv20": round(100.0 * rv, 1),
            "weight_pct": round(100.0 * held_w, 1), "regime": regime, "phase": phase,
            "live_iv": iv_now, "live_vrp": vrp_now, "cc_status": opt_action,
        })

        rel_diff = abs(next_w - held_w) / max(abs(held_w), abs(next_w), 1e-9) if (abs(held_w) > 1e-4 or abs(next_w) > 1e-4) else 0.0
        if not is_next_month_first:
            fut_action = "HOLD_LONG" if held_w > 0.005 else ("HOLD_SHORT" if held_w < -0.005 else "FLAT")
            reason = f"Mid-month hold (next rebalance 1st session of month; held {100*held_w:+.1f}% vs signal {100*next_w:+.1f}%)"
        elif np.sign(next_w) != np.sign(held_w) or abs(next_w) < 0.005:
            fut_action = "BUY_OPEN" if next_w > 0.005 else ("SELL_SHORT" if next_w < -0.005 else "CLOSE_FLAT")
            reason = f"Monthly flip: 3-pillar score {sc:+.2f} (Skew {sk_raw:+.2f}, 12M {100*r12:+.1f}%)"
        elif rel_diff >= DEADBAND:
            fut_action = "REBAL_ADD" if abs(next_w) > abs(held_w) else "REBAL_TRIM"
            reason = f"Monthly weight shift {100*rel_diff:.0f}% ≥ 20% H1 deadband"
        else:
            fut_action = "HOLD_LONG" if held_w > 0 else "HOLD_SHORT"
            reason = f"Within 20% H1 deadband (shift {100*rel_diff:.0f}%)"

        proposed_orders.append({
            "order_id": f"FP-{next_sess.strftime('%Y%m%d')}-{ROOTS[m]}",
            "session_date": str(next_sess), "market": m, "sector": SECTORS[m],
            "symbol": MARKETS[m], "cme_root": ROOTS[m], "phase": phase,
            "futures_action": fut_action,
            "current_weight_pct": round(100.0 * held_w, 1),
            "signal_weight_pct": round(100.0 * next_w, 1),
            "limit_ref": close_px, "option_overlay": opt_action,
            "quote_gate": "Require BID>0, spread<=20% mid, OI>0 (Asgn 1/4)",
            "reason": reason,
        })

    sector_summary = []
    for sec in SECTOR_ORDER:
        rows_s = [r for r in market_states if r["sector"] == sec]
        sector_summary.append({
            "sector": sec,
            "count": len(rows_s),
            "long_count": sum(1 for r in rows_s if r["weight_pct"] > 0.5),
            "short_count": sum(1 for r in rows_s if r["weight_pct"] < -0.5),
            "neutral_count": sum(1 for r in rows_s if abs(r["trend_score"]) <= 0.35),
            "net_weight_pct": round(sum(r["weight_pct"] for r in rows_s), 1),
            "gross_weight_pct": round(sum(abs(r["weight_pct"]) for r in rows_s), 1),
            "budget_pct": 20,
        })

    gross_exp = round(100.0 * float(w_upgraded.loc[last_dt].abs().sum()), 1)
    net_exp = round(100.0 * float(w_upgraded.loc[last_dt].sum()), 1)
    output = {
        "as_of": str(as_of_date),
        "next_session": str(next_sess),
        "universe_size": len(MARKETS),
        "sector_count": len(SECTOR_ORDER),
        "start": EVAL_START,
        "site_window_start": SITE_START,
        "rebalance": last_mo_rebal,
        "gross_exposure_pct": gross_exp,
        "net_exposure_pct": net_exp,
        "cash_reserve_pct": round(max(0.0, 100.0 - gross_exp), 1),
        "vol_scale_pct": round(100.0 * live_vol_scale, 0),
        "average_hold": round(average_hold_days(w_upgraded.loc[EVAL_START:]) or 0.0, 1),
        "naive_average_hold": round(average_hold_days(w_naive.loc[EVAL_START:]) or 0.0, 1),
        "dates": days.index.strftime("%Y-%m-%d").tolist(),
        "sector_momentum": sector_momentum,
        "momentum": {m: (days[m] * 100.0).round(2).tolist() for m in MARKETS},
        "market_states": market_states,
        "sector_summary": sector_summary,
        "options": option_rows,
        "curves": {
            "dates": curve_idx.strftime("%Y-%m-%d").tolist(),
            "upgraded": eq_up.round(2).tolist(),
            "naive_63d": eq_nv.round(2).tolist(),
            "ew_long": eq_ew.round(2).tolist(),
        },
        "stats_full": {
            "upgraded": perf_summary(up_sub, up_turn.loc[EVAL_START:]),
            "upgraded_2x": perf_summary(up2_sub, up_turn.loc[EVAL_START:]),
            "naive_63d": perf_summary(nv_sub, nv_turn.loc[EVAL_START:]),
            "ew_long": perf_summary(ew_sub),
        },
        "stats_oos": {
            "upgraded": perf_summary(up_net.loc[OOS_START:], up_turn.loc[OOS_START:]),
            "naive_63d": perf_summary(nv_net.loc[OOS_START:], nv_turn.loc[OOS_START:]),
            "ew_long": perf_summary(ew_net.loc[OOS_START:]),
        },
        "stats_site_window": {
            "upgraded": perf_summary(up_site, up_turn.loc[SITE_START:]),
            "naive_63d": perf_summary(nv_site, nv_turn.loc[SITE_START:]),
            "ew_long": perf_summary(ew_site),
        },
    }

    order_sheet = {
        "strategy": "FINTECH 535 Capstone · Full 22-Product U.S. Commodity Equal-Factor Core (U7e) + VRP Wheel",
        "note": "Covers all 5 U.S. commodity sectors (CME/COMEX/NYMEX/CBOT/ICE). Separate from Assignment 6 Sanji equity orders.",
        "as_of": str(as_of_date),
        "next_session_date": str(next_sess),
        "monthly_rebalance_session": is_next_month_first,
        "data_ok": True,
        "universe_size": len(MARKETS),
        "gross_exposure_pct": gross_exp,
        "net_exposure_pct": net_exp,
        "cash_reserve_pct": round(max(0.0, 100.0 - gross_exp), 1),
        "orders": proposed_orders,
    }

    path = Path(__file__).with_name("tracker.json")
    path.with_suffix(".tmp").write_text(json.dumps(output, allow_nan=False) + "\n")
    path.with_suffix(".tmp").replace(path)

    order_path = Path(__file__).with_name("proposed_orders.json")
    order_path.with_suffix(".tmp").write_text(json.dumps(order_sheet, allow_nan=False, indent=2) + "\n")
    order_path.with_suffix(".tmp").replace(order_path)
    print(f"Wrote {path} ({path.stat().st_size:,} bytes) and {order_path} ({order_path.stat().st_size:,} bytes), 22 markets, window={EVAL_START}..{output['as_of']}")


if __name__ == "__main__":
    main()
