"""Daily Yahoo Finance updater for the FINTECH 535 Final Project (`tracker.json` and `proposed_orders.json`).

Covers all 22 liquid U.S. exchange-traded commodities across 5 equal-risk sectors:
  - Metals (4): Gold, Silver, Copper, Platinum
  - Energy (4): WTI crude, Natural gas, RBOB gasoline, Heating oil
  - Grains (6): Corn, Soybeans, Chicago wheat, KC wheat, Soybean oil, Soybean meal
  - Softs (5): Sugar, Coffee, Cocoa, Cotton, Orange juice
  - Livestock (3): Live cattle, Feeder cattle, Lean hogs

Daily Yahoo proxy for the simplified 3-book futures core:
  - 25% Trend Book (Long/Cash): Price > MA120, MA40 > MA120, 120d return > 0, top 35% vol-adjusted 6M momentum
  - 25% Base Risk-Parity Book (carry-free daily proxy for the LSEG Carry Book): 5 equal-risk sectors
  - 50% Cross-Sectional Book (Market-Neutral L/S): 50% negative 252d skewness + 50% negative 12M return/vol
  - Netted, capped at 1.0x gross notional, rebalanced weekly with a 25% deadband and 10% portfolio vol cap.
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
    ("Gold", "Metals", "GC=F", "GC"),
    ("Silver", "Metals", "SI=F", "SI"),
    ("Copper", "Metals", "HG=F", "HG"),
    ("Platinum", "Metals", "PL=F", "PL"),
    ("WTI crude", "Energy", "CL=F", "CL"),
    ("Natural gas", "Energy", "NG=F", "NG"),
    ("RBOB gasoline", "Energy", "RB=F", "RB"),
    ("Heating oil", "Energy", "HO=F", "HO"),
    ("Corn", "Grains", "ZC=F", "ZC"),
    ("Soybeans", "Grains", "ZS=F", "ZS"),
    ("Chicago wheat", "Grains", "ZW=F", "ZW"),
    ("KC wheat", "Grains", "KE=F", "KE"),
    ("Soybean oil", "Grains", "ZL=F", "ZL"),
    ("Soybean meal", "Grains", "ZM=F", "ZM"),
    ("Sugar", "Softs", "SB=F", "SB"),
    ("Coffee", "Softs", "KC=F", "KC"),
    ("Cocoa", "Softs", "CC=F", "CC"),
    ("Cotton", "Softs", "CT=F", "CT"),
    ("Orange juice", "Softs", "OJ=F", "OJ"),
    ("Live cattle", "Livestock", "LE=F", "LE"),
    ("Feeder cattle", "Livestock", "GF=F", "GF"),
    ("Lean hogs", "Livestock", "HE=F", "HE"),
]

MARKETS = {m: y for m, _, y, _ in UNIVERSE}
SECTORS = {m: s for m, s, _, _ in UNIVERSE}
ROOTS = {m: r for m, _, _, r in UNIVERSE}
SECTOR_ORDER = ["Metals", "Energy", "Grains", "Softs", "Livestock"]
VOL_INDICES = {"Gold": "^GVZ", "WTI crude": "^OVX"}

COST = 0.0005
MAX_GROSS = 1.00
TARGET_VOL = 0.10
DEADBAND = 0.25
START_EPOCH = 1412121600  # 2014-10-01
EVAL_START = "2016-01-04"
OOS_START = "2024-01-02"
NY = ZoneInfo("America/New_York")
COCOA_CACHE = Path(__file__).with_name("cocoa-history.json")


def next_weekday(d: date) -> date:
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def download_closes(symbol: str, query: str, cutoff: date) -> pd.Series:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?{query}"
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as response:
        data = json.load(response)["chart"]["result"][0]
    if not data.get("timestamp"):
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    dates = (
        pd.to_datetime(data["timestamp"], unit="s", utc=True)
        .tz_convert(data["meta"]["exchangeTimezoneName"])
        .tz_localize(None)
    )
    series = pd.Series(data["indicators"]["quote"][0]["close"], index=dates, dtype=float)
    series = series.loc[series.index.date <= cutoff].dropna().sort_index()
    return series.groupby(series.index.normalize()).last()


def history(symbol: str, now: datetime, period1: int = START_EPOCH, allow_stale: bool = False) -> pd.Series:
    period2 = int(now.timestamp()) + 86400
    cutoff = now.date() if now.hour >= 19 else now.date() - timedelta(days=1)
    query = f"period1={period1}&period2={period2}&interval=1d"
    series = download_closes(symbol, query, cutoff)
    if symbol == MARKETS["Cocoa"]:
        # Yahoo sometimes supplies only the latest quote for CC=F. Retain the
        # project's daily archive and use the last hourly print for missing dates.
        cached = pd.Series(json.loads(COCOA_CACHE.read_text()), dtype=float)
        cached.index = pd.to_datetime(cached.index)
        cached = cached.loc[cached.index.date <= cutoff]
        if len(series) < len(cached) or series.empty:
            hourly = download_closes(symbol, "range=1mo&interval=1h", cutoff)
            series = series.combine_first(cached).combine_first(hourly).sort_index()
            print(f"Restored {symbol} history using cached closes and completed hourly data")
    if series.empty or (not allow_stale and (cutoff - series.index[-1].date()).days > 7):
        raise ValueError(f"Invalid or stale history for {symbol}")
    if symbol in MARKETS.values() and len(series.loc[:EVAL_START]) < 253:
        raise ValueError(f"Insufficient pre-2016 history for {symbol}: {len(series)} observations")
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


def rebal_with_deadband(w_tgt: pd.DataFrame, freq: str = "W", deadband: float = DEADBAND) -> tuple[pd.DataFrame, pd.Series]:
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


def make_5sec_book(sig: pd.DataFrame, vol60: pd.DataFrame, scale_k: float = 1.6, max_gross: float = 1.0, freq: str = "M", deadband: float = 0.20) -> pd.DataFrame:
    w_raw = pd.DataFrame(0.0, index=sig.index, columns=sig.columns)
    for sec in SECTOR_ORDER:
        cols = [m for m in sig.columns if SECTORS[m] == sec]
        sub = sig[cols] / vol60[cols]
        full_sec = (1.0 / vol60[cols]).sum(axis=1).replace(0, np.nan)
        w_raw[cols] = (sub.div(full_sec, axis=0) * (1.0 / len(SECTOR_ORDER))).fillna(0.0)
    w_raw = w_raw * scale_k
    w_tgt = w_raw.mul((max_gross / w_raw.abs().sum(axis=1)).clip(upper=1.0), axis=0).fillna(0.0)
    w, _ = rebal_with_deadband(w_tgt, freq=freq, deadband=deadband)
    return w


def main() -> None:
    now = datetime.now(NY)
    histories = {m: history(s, now) for m, s in MARKETS.items()}
    raw = pd.concat(histories, axis=1).sort_index()
    prices = raw.loc[raw.index >= "2014-10-01"].ffill(limit=3).dropna()
    if len(prices.loc[:EVAL_START]) < 253 or (now.date() - prices.index[-1].date()).days > 7:
        raise ValueError("Insufficient common price history for the commodity tracker")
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

    # Simplified 3-Book Futures Core (Yahoo daily carry-free proxy):
    # Book 1 (25%): Trend (Long/Cash)
    p = clean_px.shift(1)
    ma40 = p.rolling(40, min_periods=40).mean()
    ma120 = p.rolling(120, min_periods=120).mean()
    mom120 = p.pct_change(120, fill_method=None)
    trend_state = pd.DataFrame(
        np.select(
            [(p > ma120) & (ma40 > ma120) & (mom120 > 0), (p < ma120) & (ma40 < ma120) & (mom120 < 0)],
            [1, -1],
            default=0,
        ),
        index=prices.index,
        columns=prices.columns,
    )
    trend_rank = (mom120 / vol60).rank(axis=1, pct=True)
    w_trend = ((trend_state == 1) & (trend_rank >= 0.65)).astype(float) * (0.015 / vol60).clip(upper=0.10)
    w_trend = w_trend.mul((0.80 / w_trend.sum(axis=1).replace(0, np.nan)).clip(upper=1.0).fillna(1.0), axis=0)

    # Book 2 (25%): Base 5-Sector Risk-Parity (daily carry-free proxy)
    w_base = make_5sec_book(pd.DataFrame(0.5, index=prices.index, columns=prices.columns), vol60, scale_k=1.6, max_gross=1.0, freq="M", deadband=0.20)

    # Book 3 (50%): 5-Sector Cross-Section (50% -Skewness + 50% -12M Value)
    skew_xs = -((rets_lag.rolling(252, min_periods=180).skew().fillna(0.0).rank(axis=1, pct=True) - 0.5) * 2.0)
    val_xs = -((clean_px.pct_change(252).shift(1) / vol60).rank(axis=1, pct=True) - 0.5) * 2.0
    w_xs = make_5sec_book(0.50 * skew_xs + 0.50 * val_xs.fillna(0.0), vol60, scale_k=1.6, max_gross=1.0, freq="M", deadband=0.20)

    w_sum = 0.40 * w_trend + 0.40 * w_base + 0.80 * w_xs
    w_cap = w_sum.mul((MAX_GROSS / w_sum.abs().sum(axis=1)).clip(upper=1.0), axis=0).fillna(0.0)
    w_reb, wk_mask = rebal_with_deadband(w_cap, freq="W", deadband=DEADBAND)
    raw_r = (w_reb.shift(1) * rets).sum(axis=1)
    pvol = (raw_r.rolling(20, min_periods=15).std() * math.sqrt(252.0)).shift(1).fillna(TARGET_VOL)
    pvol_scale = (TARGET_VOL / pvol).clip(upper=1.0)
    w_upgraded = w_reb.mul(pvol_scale, axis=0)

    # Benchmarks
    r63_raw = clean_px.pct_change(63)
    r252_raw = clean_px.pct_change(252)
    naive_sig = (r63_raw.shift(1) > 0).astype(float) - (r63_raw.shift(1) < 0).astype(float)
    w_naive, _ = rebal_with_deadband(naive_sig / len(MARKETS), freq="M", deadband=0.0)
    w_ew = pd.DataFrame(1.0 / len(MARKETS), index=prices.index, columns=prices.columns)

    def run_pnl(w: pd.DataFrame, cost: float):
        gross = (w.shift(1) * rets).sum(axis=1)
        turn = w.diff().fillna(w.iloc[0]).abs().sum(axis=1)
        return gross - cost * turn, turn

    up_net, up_turn = run_pnl(w_upgraded, COST)
    up_net_2x, _ = run_pnl(w_upgraded, 2.0 * COST)
    nv_net, nv_turn = run_pnl(w_naive, COST)
    ew_net, _ = run_pnl(w_ew, 0.0)

    up_sub, up2_sub = up_net.loc[EVAL_START:], up_net_2x.loc[EVAL_START:]
    nv_sub, ew_sub = nv_net.loc[EVAL_START:], ew_net.loc[EVAL_START:]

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

    # Live per-market states & next-session proposed order sheet
    last_dt = prices.index[-1]
    as_of_date = last_dt.date()
    next_sess = next_weekday(as_of_date)
    is_next_week_first = (next_sess.isocalendar().week != as_of_date.isocalendar().week)
    last_wk_rebal = str(w_upgraded.index[wk_mask][-1].date())

    live_rv20 = (rets.rolling(20, min_periods=15).std() * math.sqrt(252.0)).iloc[-1].clip(lower=0.08, upper=1.40)
    live_skew_raw = rets.rolling(252, min_periods=180).skew().iloc[-1].fillna(0.0)
    live_vol_scale = float(pvol_scale.iloc[-1])

    market_states = []
    proposed_orders = []
    for m in MARKETS:
        r3 = float(r63_raw.loc[last_dt, m])
        r12 = float(r252_raw.loc[last_dt, m])
        rv = float(live_rv20[m])
        sk_raw = float(live_skew_raw[m])
        ds_now = int(trend_state.loc[last_dt, m])
        held_w = float(w_upgraded.loc[last_dt, m])
        next_w = float(w_cap.loc[last_dt, m] * live_vol_scale)
        close_px = round(float(prices.loc[last_dt, m]), 3 if float(prices.loc[last_dt, m]) < 20 else 2)
        iv_now = live_iv.get(m)
        vrp_now = round(iv_now - 100.0 * rv, 1) if iv_now is not None else None

        trend_lbl = "Uptrend" if ds_now == 1 else ("Downtrend" if ds_now == -1 else "Sideways")
        if held_w > 0.012:
            regime = "Long"
            if vrp_now is not None:
                opt_action = f"20Δ Covered Call (VRP {vrp_now:+.1f}%)" if vrp_now >= 2.0 else f"Skip Call (VRP {vrp_now:+.1f}% < 2%)"
            else:
                opt_action = "20Δ Covered Call if VRP ≥ 2% and no squeeze"
            if ds_now == 0:
                opt_action += " + Sideways Strangle if VRP ≥ 3%"
        elif held_w < -0.012:
            regime = "Short"
            if vrp_now is not None:
                opt_action = f"20Δ Covered Put (VRP {vrp_now:+.1f}%)" if vrp_now >= 2.0 else f"Skip Put (VRP {vrp_now:+.1f}% < 2%)"
            else:
                opt_action = "20Δ Covered Put if VRP ≥ 2%"
        elif ds_now == 0:
            regime = "Sideways"
            opt_action = "20Δ Strangle if VRP ≥ 3% (Put only in squeeze)"
        else:
            regime = "Flat"
            opt_action = "No option position"

        market_states.append({
            "market": m, "sector": SECTORS[m], "symbol": MARKETS[m], "close": close_px,
            "ret_3m": round(100.0 * r3, 1), "ret_12m": round(100.0 * r12, 1),
            "skew_1y": round(sk_raw, 2), "trend_label": trend_lbl,
            "rv20": round(100.0 * rv, 1), "weight_pct": round(100.0 * held_w, 1),
            "regime": regime, "live_iv": iv_now, "live_vrp": vrp_now, "opt_action": opt_action,
        })

        rel_diff = abs(next_w - held_w) / max(abs(held_w), abs(next_w), 1e-9) if (abs(held_w) > 1e-4 or abs(next_w) > 1e-4) else 0.0
        if not is_next_week_first:
            fut_action = "HOLD_LONG" if held_w > 0.005 else ("HOLD_SHORT" if held_w < -0.005 else "FLAT")
            reason = f"Mid-week hold (weekly rebalance; current {100*held_w:+.1f}% vs target {100*next_w:+.1f}%)"
        elif np.sign(next_w) != np.sign(held_w) or abs(next_w) < 0.005:
            fut_action = "BUY_OPEN" if next_w > 0.005 else ("SELL_SHORT" if next_w < -0.005 else "CLOSE_FLAT")
            reason = f"Weekly signal change ({trend_lbl}, Skew {sk_raw:+.2f}, 12M {100*r12:+.1f}%)"
        elif rel_diff >= DEADBAND:
            fut_action = "REBAL_ADD" if abs(next_w) > abs(held_w) else "REBAL_TRIM"
            reason = f"Weight change {100*rel_diff:.0f}% exceeds 25% deadband"
        else:
            fut_action = "HOLD_LONG" if held_w > 0 else "HOLD_SHORT"
            reason = f"Within 25% deadband (shift {100*rel_diff:.0f}%)"

        proposed_orders.append({
            "order_id": f"FP-{next_sess.strftime('%Y%m%d')}-{ROOTS[m]}",
            "session_date": str(next_sess), "market": m, "sector": SECTORS[m],
            "symbol": MARKETS[m], "cme_root": ROOTS[m], "regime": regime,
            "futures_action": fut_action,
            "current_weight_pct": round(100.0 * held_w, 1),
            "signal_weight_pct": round(100.0 * next_w, 1),
            "limit_ref": close_px, "option_overlay": opt_action,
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
            "sideways_count": sum(1 for r in rows_s if r["trend_label"] == "Sideways"),
            "net_weight_pct": round(sum(r["weight_pct"] for r in rows_s), 1),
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
        "rebalance": last_wk_rebal,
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
    }

    order_sheet = {
        "strategy": "FINTECH 535 Final Project · U.S. Commodity Futures & Options Strategy",
        "note": "Covers 22 U.S. exchange-traded commodities across 5 sectors. Separate from Assignment 6 Sanji equity orders.",
        "as_of": str(as_of_date),
        "next_session_date": str(next_sess),
        "weekly_rebalance_session": is_next_week_first,
        "data_ok": True,
        "universe_size": len(MARKETS),
        "gross_exposure_pct": gross_exp,
        "net_exposure_pct": net_exp,
        "cash_reserve_pct": round(max(0.0, 100.0 - gross_exp), 1),
        "orders": proposed_orders,
    }

    path = Path(__file__).with_name("tracker.json")
    cocoa = {str(day.date()): float(value) for day, value in histories["Cocoa"].items()}
    files = {
        path: json.dumps(output, allow_nan=False),
        path.with_name("proposed_orders.json"): json.dumps(order_sheet, allow_nan=False, indent=2),
        COCOA_CACHE: json.dumps(cocoa, allow_nan=False, indent=2, sort_keys=True),
    }
    for destination, content in files.items():
        destination.with_suffix(".tmp").write_text(content + "\n")
        destination.with_suffix(".tmp").replace(destination)
    order_path = path.with_name("proposed_orders.json")
    print(f"Wrote {path} ({path.stat().st_size:,} bytes) and {order_path} ({order_path.stat().st_size:,} bytes), window={EVAL_START}..{output['as_of']}, Yahoo Sh={output['stats_full']['upgraded']['sharpe']:+.3f}")


if __name__ == "__main__":
    main()
