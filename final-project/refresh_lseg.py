"""Build the 11-year (2016-2026) U.S. commodity futures & options study bundle
(`final-project/lseg_study.json`) from cached LSEG exchange data.

Data sources:
  - Roll-adjusted Bloomberg Commodity Excess-Return Subindices (.BCOM*, 22 products, 5 sectors)
  - LSEG front-month (c1) and second-nearby (c2) futures settlements and OHLC
  - LSEG continuous CME/ICE ATM option implied volatility across 10->17 markets + live quotes

Simplified Strategy Architecture (all signals strictly T-1 causal, unlevered 1.0x max gross):
  Futures Core (25% Trend + 25% Carry + 50% Cross-Section, weekly 25% deadband, 10% vol cap):
    1. Trend Book (25%, Long/Cash): Price > MA120, MA40 > MA120, 120d return > 0, Carry >= -4%,
       top 35% vol-adjusted 6M momentum; sized inversely to 60-day volatility.
    2. Carry Book (25%, Long-Tilted): 5-sector equal risk budget tilted by 21d average roll yield.
    3. Cross-Section Book (50%, Market-Neutral L/S): 5-sector equal risk budget on
       50% negative 252d return skewness + 50% negative 12M vol-adjusted return (value).
  Monthly 20-Delta Options Overlay (max 2/sector, skip when VRP < 2% or flat contango + cheap IV):
    1. Covered Call on net longs (> 1.2%), vetoed during physical squeezes (Carry > 0 and IV_c1 >= IV_c2).
    2. Covered Put on net shorts (< -1.2%).
    3. Sideways Income (when Trend is flat): 20d Strangle when VRP >= 3% (no squeeze), or 20d Put only in a squeeze.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

UNIVERSE = [
    ("Gold", "Metals", "GCc1", "GCc2", 2.0, ["GCATM+1c2", "GCATM+1c1"]),
    ("Silver", "Metals", "SIc1", "SIc2", 2.0, ["SIATM+1c2", "SIATM+1c1", "SIATM+2c2"]),
    ("Copper", "Metals", "HGc1", "HGc2", 2.0, ["HGATM+1c2", "HGATM+1c1"]),
    ("Platinum", "Metals", "PLc1", "PLc2", 3.0, ["PLATM+1c2", "PLATM+1c1"]),
    ("WTI crude", "Energy", "CLc1", "CLc2", 1.0, ["CLATM+1c2", "CLATM+1c1"]),
    ("Natural gas", "Energy", "NGc1", "NGc2", 1.0, ["NGATM+1c2", "NGATM+1c1", "NGATM+2c2"]),
    ("RBOB gasoline", "Energy", "RBc1", "RBc2", 1.0, ["RBATM+1c2", "RBATM+1c1"]),
    ("Heating oil", "Energy", "HOc1", "HOc2", 1.0, ["HOATM+1c2", "HOATM+1c1"]),
    ("Corn", "Grains", "Cc1", "Cc2", 2.5, ["CATM+2c2", "CATM+1c2", "CATM+1c1"]),
    ("Soybeans", "Grains", "Sc1", "Sc2", 2.0, ["SATM+2c2", "SATM+2c1", "SATM+1c2"]),
    ("Chicago wheat", "Grains", "Wc1", "Wc2", 2.5, ["WATM+2c2", "WATM+2c1", "WATM+1c2"]),
    ("KC wheat", "Grains", "KWc1", "KWc2", 2.5, ["KWATM+2c2", "KWATM+1c2", "KWATM+1c1"]),
    ("Soybean oil", "Grains", "BOc1", "BOc2", 1.5, ["BOATM+2c2", "BOATM+1c2", "BOATM+1c1"]),
    ("Soybean meal", "Grains", "SMc1", "SMc2", 1.5, ["SMATM+2c2", "SMATM+1c2", "SMATM+1c1"]),
    ("Sugar", "Softs", "SBc1", "SBc2", 3.0, ["SBATM+1c2", "SBATM+1c1", "SBATM+2c2"]),
    ("Coffee", "Softs", "KCc1", "KCc2", 2.5, ["KCATM+1c2", "KCATM+1c1", "KCATM+2c2"]),
    ("Cocoa", "Softs", "CCc1", "CCc2", 2.5, ["CCATM+1c2", "CCATM+1c1", "CCATM+2c2"]),
    ("Cotton", "Softs", "CTc1", "CTc2", 2.5, ["CTATM+1c2", "CTATM+1c1", "CTATM+2c2"]),
    ("Orange juice", "Softs", "OJc1", "OJc2", 2.0, ["OJATM+1c2", "OJATM+1c1"]),
    ("Live cattle", "Livestock", "LCc1", "LCc2", 2.0, ["LCATM+1c2", "LCATM+1c1"]),
    ("Feeder cattle", "Livestock", "FCc1", "FCc2", 1.5, ["FCATM+1c2", "FCATM+1c1"]),
    ("Lean hogs", "Livestock", "LHc1", "LHc2", 2.0, ["LHATM+1c2", "LHATM+1c1"]),
]
NAMES = [u[0] for u in UNIVERSE]
SECTORS = {u[0]: u[1] for u in UNIVERSE}
C1_MAP = {u[0]: u[2] for u in UNIVERSE}
C2_MAP = {u[0]: u[3] for u in UNIVERSE}
GAP_MO = {u[0]: u[4] for u in UNIVERSE}
OPT_CANDS = {u[0]: u[5] for u in UNIVERSE}
SECTOR_ORDER = ["Metals", "Energy", "Grains", "Softs", "Livestock"]
COST_1X = 0.0005
EVAL_START = "2016-01-04"
IS_END = "2023-12-29"
OOS_START = "2024-01-02"


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def inv_norm_cdf(p: float) -> float:
    lo, hi = -4.0, 4.0
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        if norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def b76_call(otm: float, sigma: float, tau: float) -> float:
    if sigma <= 1e-6 or tau <= 1e-6:
        return max(0.0, -otm)
    k = 1.0 + otm
    vs = sigma * math.sqrt(tau)
    d1 = (-math.log(k) + 0.5 * sigma * sigma * tau) / vs
    return max(0.0, norm_cdf(d1) - k * norm_cdf(d1 - vs))


def b76_put(otm_dn: float, sigma: float, tau: float) -> float:
    if sigma <= 1e-6 or tau <= 1e-6:
        return max(0.0, -otm_dn)
    k = max(1e-6, 1.0 - otm_dn)
    vs = sigma * math.sqrt(tau)
    d1 = (-math.log(k) + 0.5 * sigma * sigma * tau) / vs
    return max(0.0, k * norm_cdf(-(d1 - vs)) - norm_cdf(-d1))


def b76_call_otm(delta_t: float, sigma: float, tau: float) -> float:
    d1 = inv_norm_cdf(delta_t)
    return math.exp(0.5 * sigma * sigma * tau - d1 * sigma * math.sqrt(tau)) - 1.0


def b76_put_otm(abs_delta: float, sigma: float, tau: float) -> float:
    d1 = inv_norm_cdf(1.0 - abs_delta)
    return 1.0 - math.exp(0.5 * sigma * sigma * tau - d1 * sigma * math.sqrt(tau))


def invert_b76_iv(price_pct: float, otm: float, tau: float) -> float:
    if not (np.isfinite(price_pct) and price_pct > max(0.0, -otm) and tau > 0):
        return np.nan
    lo, hi = 0.04, 2.0
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        if b76_call(otm, mid, tau) < price_pct:
            lo = mid
        else:
            hi = mid
    return 50.0 * (lo + hi)


def perf_stats(r: pd.Series, turn: pd.Series | None = None) -> dict:
    r = r.dropna()
    ann_ret = float(r.mean() * 252.0)
    ann_vol = float(r.std(ddof=1) * math.sqrt(252.0))
    sh = ann_ret / ann_vol if ann_vol > 1e-9 else 0.0
    eq = (1.0 + r).cumprod()
    cagr = float(eq.iloc[-1] ** (252.0 / len(r)) - 1.0)
    mdd = float((eq / eq.cummax() - 1.0).min())
    t_ann = float(turn.reindex(r.index).fillna(0.0).mean() * 252.0) if turn is not None else 0.0
    return {
        "cagr": round(100.0 * cagr, 2),
        "vol": round(100.0 * ann_vol, 2),
        "sharpe": round(sh, 3),
        "mdd": round(100.0 * mdd, 2),
        "turn": round(t_ann, 2),
    }


def rebal_deadband(w_tgt: pd.DataFrame, freq: str = "W", deadband: float = 0.25) -> pd.DataFrame:
    idx = w_tgt.index
    if freq == "M":
        mask = (~idx.to_period("M").duplicated()).tolist()
    elif freq == "W":
        iso = idx.isocalendar()
        wk = iso.year.astype(str) + "-" + iso.week.astype(str)
        mask = (~pd.Series(wk.values, index=idx).duplicated()).tolist()
    else:
        mask = [True] * len(idx)
    out = np.zeros_like(w_tgt.values)
    cur = np.zeros(w_tgt.shape[1])
    vals = w_tgt.values
    for i in range(len(idx)):
        if mask[i]:
            tv = vals[i]
            for j in range(len(cur)):
                if deadband <= 0 or np.sign(tv[j]) != np.sign(cur[j]) or abs(tv[j]) < 1e-9:
                    cur[j] = tv[j]
                elif abs(tv[j] - cur[j]) / max(abs(cur[j]), abs(tv[j]), 1e-9) >= deadband:
                    cur[j] = tv[j]
        out[i] = cur
    return pd.DataFrame(out, index=idx, columns=w_tgt.columns)


def backtest(w: pd.DataFrame, rets: pd.DataFrame, cost: float = COST_1X, lag: int = 1) -> tuple[pd.Series, pd.Series]:
    gross = (w.shift(lag) * rets).sum(axis=1)
    turn = w.diff().fillna(w.iloc[0]).abs().sum(axis=1)
    return gross - cost * turn, turn


def make_5sec_book(
    sig: pd.DataFrame,
    vol60: pd.DataFrame,
    scale_k: float = 1.6,
    max_gross: float = 1.0,
    freq: str = "M",
    deadband: float = 0.20,
) -> pd.DataFrame:
    """Equal 20% risk budget to each of the 5 sectors, inverse-60d-vol weighted within sector."""
    w_raw = pd.DataFrame(0.0, index=sig.index, columns=sig.columns)
    for sec in SECTOR_ORDER:
        cols = [m for m in sig.columns if SECTORS[m] == sec]
        sub = sig[cols] / vol60[cols]
        full_sec = (1.0 / vol60[cols]).sum(axis=1).replace(0, np.nan)
        w_raw[cols] = (sub.div(full_sec, axis=0) * (1.0 / len(SECTOR_ORDER))).fillna(0.0)
    w_raw = w_raw * scale_k
    tg = w_raw.abs().sum(axis=1)
    w_tgt = w_raw.mul((max_gross / tg).clip(upper=1.0), axis=0).fillna(0.0)
    return rebal_deadband(w_tgt, freq=freq, deadband=deadband)


def compute_simplified_core(px: pd.DataFrame, c1: pd.DataFrame, c2: pd.DataFrame):
    """Simplified 3-Book Futures Core: 25% Trend + 25% Carry + 50% Cross-Section (strictly T-1 causal)."""
    rets = px.pct_change().fillna(0.0)
    rets_lag = rets.shift(1).fillna(0.0)
    vol60 = (rets_lag.rolling(60, min_periods=30).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)

    c1_pos = c1.where(c1 > 0.5)
    ann_carry = pd.DataFrame(
        {m: ((c1_pos[m] - c2[m]) / c2[m]) * (12.0 / GAP_MO[m]) for m in px.columns}
    ).shift(1).rolling(21, min_periods=5).mean().fillna(0.0)

    # Book 1: Simple Long/Cash Trend (MA40 > MA120, Price > MA120, 120d mom > 0, Carry >= -4%, Top 35%)
    p = px.shift(1)
    ma40 = p.rolling(40, min_periods=40).mean()
    ma120 = p.rolling(120, min_periods=120).mean()
    mom120 = p.pct_change(120)
    trend_state = pd.DataFrame(
        np.select(
            [(p > ma120) & (ma40 > ma120) & (mom120 > 0), (p < ma120) & (ma40 < ma120) & (mom120 < 0)],
            [1, -1],
            default=0,
        ),
        index=px.index,
        columns=px.columns,
    )
    trend_rank = (mom120 / vol60).rank(axis=1, pct=True)
    w_trend = ((trend_state == 1) & (ann_carry >= -0.04) & (trend_rank >= 0.65)).astype(float) * (0.015 / vol60).clip(upper=0.10)
    w_trend = w_trend.mul((0.80 / w_trend.sum(axis=1).replace(0, np.nan)).clip(upper=1.0).fillna(1.0), axis=0)

    # Book 2: 5-Sector Term-Structure Carry (long-tilted)
    carry_score = (0.50 + 0.50 * np.tanh(ann_carry * 6.0)).clip(0.0, 1.0)
    w_carry = make_5sec_book(carry_score, vol60, scale_k=1.6, max_gross=1.0, freq="M", deadband=0.20)

    # Book 3: 5-Sector Cross-Sectional L/S (50% negative 252d Skewness + 50% negative 12M Value)
    skew_xs = -((rets_lag.rolling(252, min_periods=180).skew().fillna(0.0).rank(axis=1, pct=True) - 0.5) * 2.0)
    val_xs = -((c2.pct_change(252).shift(1) / vol60).rank(axis=1, pct=True) - 0.5) * 2.0
    w_xs = make_5sec_book(0.50 * skew_xs + 0.50 * val_xs.fillna(0.0), vol60, scale_k=1.6, max_gross=1.0, freq="M", deadband=0.20)

    # Netted portfolio: 25% Trend (0.40) + 25% Carry (0.40) + 50% Cross-Section (0.80), capped 1.0x gross
    w_sum = 0.40 * w_trend + 0.40 * w_carry + 0.80 * w_xs
    w_cap = w_sum.mul((1.0 / w_sum.abs().sum(axis=1)).clip(upper=1.0), axis=0).fillna(0.0)
    w_reb = rebal_deadband(w_cap, freq="W", deadband=0.25)

    # Causal 10% portfolio volatility cap
    raw_r = (w_reb.shift(1) * rets).sum(axis=1)
    pvol = (raw_r.rolling(20, min_periods=15).std() * math.sqrt(252.0)).shift(1).fillna(0.10)
    vscale = (0.10 / pvol).clip(upper=1.0)
    w_net = w_reb.mul(vscale, axis=0)

    # Return components for attribution
    return {
        "w_net": w_net,
        "w_trend": w_trend,
        "w_carry": w_carry,
        "w_xs": w_xs,
        "trend_state": trend_state,
        "ann_carry": ann_carry,
        "vol60": vol60,
        "vscale": vscale,
    }


def load_iv_and_vts(cache_dir: Path, c2: pd.DataFrame, yahoo: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    iv_main = pd.DataFrame(index=c2.index, columns=c2.columns, dtype=float)
    iv_c1 = pd.DataFrame(index=c2.index, columns=c2.columns, dtype=float)
    iv_c2 = pd.DataFrame(index=c2.index, columns=c2.columns, dtype=float)
    if "GVZ" in yahoo.columns:
        iv_main["Gold"] = yahoo["GVZ"].reindex(c2.index)
    if "OVX" in yahoo.columns:
        iv_main["WTI crude"] = yahoo["OVX"].reindex(c2.index)
    for nm in c2.columns:
        for oric in OPT_CANDS[nm]:
            safe = oric.replace("+", "p").replace("-", "m")
            p = cache_dir / f"lseg_opt_{safe}.csv"
            if not p.exists():
                continue
            df = pd.read_csv(p, index_col=0, parse_dates=True)
            df.index = pd.to_datetime(df.index).tz_localize(None)
            raw_iv = pd.Series(np.nan, index=c2.index, dtype=float)
            if "IMP_VOLT" in df.columns:
                tmp = pd.to_numeric(df["IMP_VOLT"], errors="coerce")
                raw_iv = raw_iv.combine_first(tmp.where((tmp >= 8.0) & (tmp <= 160.0)).reindex(c2.index))
            if "SETTLE" in df.columns:
                st = pd.to_numeric(df["SETTLE"], errors="coerce").reindex(c2.index)
                tau = 50.0 / 365.0 if "c2" in oric else 25.0 / 365.0
                inv = pd.Series(
                    [invert_b76_iv(a / b, 0.01, tau) if (np.isfinite(a) and np.isfinite(b) and b > 0) else np.nan
                     for a, b in zip(st, c2[nm])],
                    index=c2.index,
                )
                raw_iv = raw_iv.combine_first(inv)
            iv_main[nm] = iv_main[nm].combine_first(raw_iv)
            if "c1" in oric:
                iv_c1[nm] = iv_c1[nm].combine_first(raw_iv)
            elif "c2" in oric:
                iv_c2[nm] = iv_c2[nm].combine_first(raw_iv)
    iv_main = iv_main.ffill(limit=5)
    vts = iv_c1.ffill(limit=5) - iv_c2.ffill(limit=5)
    return iv_main, vts


def build_study(cache_dir: Path, out_path: Path) -> None:
    px = pd.read_csv(cache_dir / "lseg_bcom_excess_return.csv", index_col=0, parse_dates=True)[NAMES].ffill().dropna()
    c1 = pd.read_csv(cache_dir / "lseg_c1_settle.csv", index_col=0, parse_dates=True)[NAMES].reindex(px.index).ffill()
    c2 = pd.read_csv(cache_dir / "lseg_c2_settle.csv", index_col=0, parse_dates=True)[NAMES].reindex(px.index).ffill()
    yahoo = pd.read_csv(cache_dir / "yahoo_all_us.csv", index_col=0, parse_dates=True)
    as_of = str(px.index[-1].date())
    rets = px.pct_change().fillna(0.0)

    core = compute_simplified_core(px, c1, c2)
    w_net = core["w_net"]
    trend_state = core["trend_state"]
    ann_carry = core["ann_carry"]
    vol60 = core["vol60"]

    r_fut_1x, t_fut = backtest(w_net, rets, COST_1X)
    r_fut_2x, _ = backtest(w_net, rets, 2.0 * COST_1X)
    r_fut_3x, _ = backtest(w_net, rets, 3.0 * COST_1X)
    r_fut_t2, _ = backtest(w_net, rets, COST_1X, lag=2)

    # Benchmarks
    w_ew = pd.DataFrame(1.0 / len(NAMES), index=px.index, columns=NAMES)
    r_ew, _ = backtest(w_ew, rets, 0.0)
    r63 = px.pct_change(63).shift(1)
    w_naive = rebal_deadband(((r63 > 0).astype(float) - (r63 < 0).astype(float)) / len(NAMES), "M", 0.0)
    r_nv, t_nv = backtest(w_naive, rets, COST_1X)
    r_nv_2x, _ = backtest(w_naive, rets, 2.0 * COST_1X)

    # Prefix-invariance verification (run core truncated at IS_END and confirm zero drift)
    trunc = compute_simplified_core(px.loc[:IS_END], c1.loc[:IS_END], c2.loc[:IS_END])
    prefix_max_diff = float((w_net.loc[EVAL_START:IS_END] - trunc["w_net"].loc[EVAL_START:IS_END]).abs().max().max())

    # Simplified 3-Rule Monthly Options Overlay (20-delta, max 2/sector, hold to expiry)
    iv_df, vts_df = load_iv_and_vts(cache_dir, c2, yahoo)
    rv20_pct = rets.rolling(20, min_periods=15).std() * math.sqrt(252.0) * 100.0
    vrp_df = iv_df - rv20_pct
    opt_mkts = [nm for nm in NAMES if iv_df[nm].notna().sum() >= 200]
    w_unit = make_5sec_book(pd.DataFrame(1.0, index=px.index, columns=NAMES), vol60, scale_k=1.0, max_gross=1.0, freq="M", deadband=0.0)

    idx16 = px.loc[EVAL_START:].index
    rebs = idx16[~idx16.to_period("M").duplicated()]

    def sim_leg(d0, d1, sub, nm, side, otm, iv0):
        tau0 = max((d1 - d0).days, 18) / 365.0
        f0 = float(c2.loc[d0, nm])
        fp = c2.loc[sub, nm].values
        ivp = iv_df.loc[sub, nm].ffill().fillna(iv0).values
        strike = f0 * (1.0 + otm) if side == "C" else f0 * (1.0 - otm)
        p0 = b76_call(otm, iv0 / 100.0, tau0) if side == "C" else b76_put(otm, iv0 / 100.0, tau0)
        prev = p0
        dd = np.zeros(len(sub))
        for j in range(1, len(sub)):
            rem = max((d1 - sub[j]).days, 0)
            fj = fp[j]
            if rem == 0:
                vj = (max(fj - strike, 0.0) if side == "C" else max(strike - fj, 0.0)) / f0
            else:
                vj = (
                    b76_call(strike / fj - 1.0, ivp[j] / 100.0, rem / 365.0)
                    if side == "C"
                    else b76_put(1.0 - strike / fj, ivp[j] / 100.0, rem / 365.0)
                ) * (fj / f0)
            dd[j] = -(vj - prev)
            prev = vj
        c_en = 0.0005 + 0.05 * p0
        e0 = np.eye(1, len(sub), 0)[0]
        assigned = (fp[-1] > strike) if side == "C" else (fp[-1] < strike)
        return dd - e0 * c_en, dd - e0 * 2.0 * c_en, p0, bool(assigned)

    def pick_cap(cands, cap=2):
        p, cnt = [], {}
        for r in sorted(cands, key=lambda x: x[0], reverse=True):
            sec = SECTORS[r[1]]
            if cnt.get(sec, 0) < cap:
                p.append(r)
                cnt[sec] = cnt.get(sec, 0) + 1
        return p

    sl = {k: [pd.Series(0.0, index=px.index), pd.Series(0.0, index=px.index), []] for k in ("cc", "cp", "strg", "sqp")}
    for k in range(len(rebs) - 1):
        d0, d1 = rebs[k], rebs[k + 1]
        sub = px.loc[d0:d1].index
        if len(sub) < 5:
            continue
        tau0 = max((d1 - d0).days, 18) / 365.0
        cc_c, cp_c, stg_c, sqp_c = [], [], [], []
        for nm in opt_mkts:
            iv0 = float(iv_df.shift(1).loc[d0, nm])
            rv0 = float(rv20_pct.shift(1).loc[d0, nm])
            if not (np.isfinite(iv0) and np.isfinite(rv0)):
                continue
            vrp0 = iv0 - rv0
            if vrp0 < 2.0:
                continue
            vts0 = float(vts_df.shift(1).loc[d0, nm])
            iv_rich = bool(np.isfinite(vts0) and vts0 >= 0.0)
            fut_backw = bool(ann_carry.loc[d0, nm] > 0.0)
            is_sq = fut_backw and iv_rich
            if (not fut_backw) and (not iv_rich):
                continue
            w_m = float(w_net.loc[d0, nm])
            wu = float(w_unit.loc[d0, nm])
            ds0 = int(trend_state.loc[d0, nm])

            if w_m > 0.012 and not is_sq:
                cc_c.append((vrp0, nm, w_m, iv0))
            if w_m < -0.012:
                cp_c.append((vrp0, nm, abs(w_m), iv0))
            if ds0 == 0:
                if is_sq:
                    sqp_c.append((vrp0, nm, 0.65 * wu, iv0))
                elif vrp0 >= 3.0:
                    stg_c.append((vrp0, nm, 0.55 * wu, iv0))

        for vrp0, nm, w, iv0 in pick_cap(cc_c):
            oc = float(np.clip(b76_call_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.15))
            d1x, d2x, p0, asg = sim_leg(d0, d1, sub, nm, "C", oc, iv0)
            sl["cc"][0].loc[sub] += w * d1x
            sl["cc"][1].loc[sub] += w * d2x
            sl["cc"][2].append({"market": nm, "net": float(d1x.sum()), "prem": p0, "assigned": asg})

        for vrp0, nm, w, iv0 in pick_cap(cp_c):
            op = float(np.clip(b76_put_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.15))
            d1x, d2x, p0, asg = sim_leg(d0, d1, sub, nm, "P", op, iv0)
            sl["cp"][0].loc[sub] += w * d1x
            sl["cp"][1].loc[sub] += w * d2x
            sl["cp"][2].append({"market": nm, "net": float(d1x.sum()), "prem": p0, "assigned": asg})

        for vrp0, nm, w, iv0 in pick_cap(stg_c):
            oc = float(np.clip(b76_call_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.15))
            op = float(np.clip(b76_put_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.15))
            c1x, c2x, pc, _ = sim_leg(d0, d1, sub, nm, "C", oc, iv0)
            p1x, p2x, pp, _ = sim_leg(d0, d1, sub, nm, "P", op, iv0)
            sl["strg"][0].loc[sub] += w * (c1x + p1x)
            sl["strg"][1].loc[sub] += w * (c2x + p2x)
            sl["strg"][2].append({"market": nm, "net": float((c1x + p1x).sum()), "prem": pc + pp})

        for vrp0, nm, w, iv0 in pick_cap(sqp_c):
            op = float(np.clip(b76_put_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.15))
            d1x, d2x, p0, asg = sim_leg(d0, d1, sub, nm, "P", op, iv0)
            sl["sqp"][0].loc[sub] += w * d1x
            sl["sqp"][1].loc[sub] += w * d2x
            sl["sqp"][2].append({"market": nm, "net": float(d1x.sum()), "prem": p0, "assigned": asg})

    r_opt_1x = sl["cc"][0] + sl["cp"][0] + sl["strg"][0] + sl["sqp"][0]
    r_opt_2x = sl["cc"][1] + sl["cp"][1] + sl["strg"][1] + sl["sqp"][1]
    r_full_1x = r_fut_1x + r_opt_1x
    r_full_2x = r_fut_2x + r_opt_2x
    r_cc_only_1x = r_fut_1x + sl["cc"][0]
    r_cc_only_2x = r_fut_2x + sl["cc"][1]

    def mk_perf_row(label: str, desc: str, r1: pd.Series, r2: pd.Series, turn: pd.Series | None = None, trades: int | None = None, highlight: bool = False):
        a1, a2 = r1.loc[EVAL_START:], r2.loc[EVAL_START:]
        st = perf_stats(a1, turn.loc[EVAL_START:] if turn is not None else None)
        return {
            "label": label,
            "desc": desc,
            "highlight": highlight,
            "trades": trades,
            "sh_16_19": perf_stats(a1.loc[:"2019-12-31"])["sharpe"],
            "is_sharpe": perf_stats(a1.loc[:IS_END])["sharpe"],
            "oos_sharpe": perf_stats(a1.loc[OOS_START:])["sharpe"],
            "full_sharpe": st["sharpe"],
            "full_2x_sharpe": perf_stats(a2)["sharpe"],
            "cagr": st["cagr"],
            "vol": st["vol"],
            "mdd": st["mdd"],
            "turn": st["turn"] if turn is not None else None,
        }

    total_opt_trades = sum(len(sl[k][2]) for k in sl)
    summary_table = [
        mk_perf_row("Equal-weight long basket (22)", "Passive benchmark across all 5 sectors", r_ew, r_ew),
        mk_perf_row("Original 63-day monthly trend (22)", "Simple sign of 3-month return, 1/22 each", r_nv, r_nv_2x, t_nv),
        mk_perf_row("Simplified 3-Book Futures Core", "25% Trend + 25% Carry + 50% Cross-Section (1.0×)", r_fut_1x, r_fut_2x, t_fut),
        mk_perf_row("Futures Core + Covered Call only", "Adds 20Δ calls on calm longs (squeeze veto)", r_cc_only_1x, r_cc_only_2x, t_fut, trades=len(sl["cc"][2])),
        mk_perf_row("Full Strategy (Futures + 3-Rule Options)", "Covered Call + Covered Put + Sideways Strangle/Put", r_full_1x, r_full_2x, t_fut, trades=total_opt_trades, highlight=True),
    ]

    # Standalone book attribution
    r_b1, _ = backtest(core["w_trend"], rets, COST_1X)
    r_b2, _ = backtest(core["w_carry"], rets, COST_1X)
    r_b3, _ = backtest(core["w_xs"], rets, COST_1X)
    book_summary = [
        {
            "book": "Trend (25%)",
            "role": "Long/Cash uptrend filter (MA40 > MA120, 6M mom > 0, Carry ≥ −4%, top 35%)",
            "standalone_sharpe": perf_stats(r_b1.loc[EVAL_START:])["sharpe"],
            "oos_sharpe": perf_stats(r_b1.loc[OOS_START:])["sharpe"],
            "mdd": perf_stats(r_b1.loc[EVAL_START:])["mdd"],
        },
        {
            "book": "Carry (25%)",
            "role": "Long-tilted 5-sector risk parity weighted by 21-day front-to-second roll yield",
            "standalone_sharpe": perf_stats(r_b2.loc[EVAL_START:])["sharpe"],
            "oos_sharpe": perf_stats(r_b2.loc[OOS_START:])["sharpe"],
            "mdd": perf_stats(r_b2.loc[EVAL_START:])["mdd"],
        },
        {
            "book": "Cross-Section (50%)",
            "role": "Market-neutral L/S within 5 sectors: 50% −Skewness (252d) + 50% −12M Value",
            "standalone_sharpe": perf_stats(r_b3.loc[EVAL_START:])["sharpe"],
            "oos_sharpe": perf_stats(r_b3.loc[OOS_START:])["sharpe"],
            "mdd": perf_stats(r_b3.loc[EVAL_START:])["mdd"],
        },
        {
            "book": "Options Overlay",
            "role": f"3-rule monthly 20Δ desk ({total_opt_trades} trades, +{r_opt_1x.loc[EVAL_START:].sum()*100:.2f}% net PnL)",
            "standalone_sharpe": perf_stats(r_opt_1x.loc[EVAL_START:])["sharpe"],
            "oos_sharpe": perf_stats(r_opt_1x.loc[OOS_START:])["sharpe"],
            "mdd": perf_stats(r_opt_1x.loc[EVAL_START:])["mdd"],
        },
    ]

    # Option sleeve summary
    opt_sleeves = []
    for key, label, rule in [
        ("cc", "Covered Call (Longs)", "Net long > 1.2%, VRP ≥ 2%, no physical squeeze"),
        ("cp", "Covered Put (Shorts)", "Net short < −1.2%, VRP ≥ 2%, active curve"),
        ("strg", "Sideways Strangle", "Trend flat, VRP ≥ 3%, no physical squeeze"),
        ("sqp", "Squeeze-Floor Put", "Trend flat, physical squeeze (Call vetoed, Put only)"),
    ]:
        logs = sl[key][2]
        wr = round(100.0 * float(np.mean([x["net"] > 0 for x in logs])), 1) if logs else 0.0
        opt_sleeves.append({
            "sleeve": label,
            "rule": rule,
            "trades": len(logs),
            "win_rate_pct": wr,
            "cum_pnl_pct": round(float(sl[key][0].loc[EVAL_START:].sum() * 100.0), 2),
            "sharpe_1x": perf_stats(sl[key][0].loc[EVAL_START:])["sharpe"],
            "sharpe_2x": perf_stats(sl[key][1].loc[EVAL_START:])["sharpe"],
        })

    # Calendar-year returns (2016..2026)
    yearly = []
    for yr in range(2016, px.index[-1].year + 1):
        sy = str(yr)
        if sy in r_fut_1x.index.year.astype(str).values:
            yearly.append({
                "year": yr,
                "ew_long": round(100.0 * float((1.0 + r_ew.loc[sy]).prod() - 1.0), 2),
                "futures_core": round(100.0 * float((1.0 + r_fut_1x.loc[sy]).prod() - 1.0), 2),
                "options_pnl": round(100.0 * float(r_opt_1x.loc[sy].sum()), 2),
                "full_strategy": round(100.0 * float((1.0 + r_full_1x.loc[sy]).prod() - 1.0), 2),
            })

    # Live contract-matched CME quotes + OHLC inspector
    live_calls = json.loads((cache_dir / "lseg_live_calls_5sectors.json").read_text()) if (cache_dir / "lseg_live_calls_5sectors.json").exists() else []
    live_puts = json.loads((cache_dir / "lseg_live_puts_5sectors.json").read_text()) if (cache_dir / "lseg_live_puts_5sectors.json").exists() else []

    ohlc_inspector = {}
    for nm in NAMES:
        p_c2 = cache_dir / f"lseg_{C2_MAP[nm]}.csv"
        p_c1 = cache_dir / f"lseg_{C1_MAP[nm]}.csv"
        if not p_c2.exists():
            continue
        df2 = pd.read_csv(p_c2, index_col=0, parse_dates=True).sort_index()
        df2.index = pd.to_datetime(df2.index).tz_localize(None)
        close2 = pd.to_numeric(df2["SETTLE"], errors="coerce").combine_first(pd.to_numeric(df2["TRDPRC_1"], errors="coerce"))
        open2 = pd.to_numeric(df2["OPEN_PRC"], errors="coerce").combine_first(close2)
        high2 = pd.to_numeric(df2["HIGH_1"], errors="coerce").combine_first(pd.concat([open2, close2], axis=1).max(axis=1))
        low2 = pd.to_numeric(df2["LOW_1"], errors="coerce").combine_first(pd.concat([open2, close2], axis=1).min(axis=1))
        bar_df = pd.DataFrame({
            "o": open2, "h": high2, "l": low2, "c": close2,
            "ma40": close2.rolling(40, min_periods=20).mean(),
            "ma120": close2.rolling(120, min_periods=60).mean(),
        }).dropna().tail(65)
        slope_pct = None
        if p_c1.exists():
            df1 = pd.read_csv(p_c1, index_col=0, parse_dates=True).sort_index()
            close1 = pd.to_numeric(df1["SETTLE"], errors="coerce").combine_first(pd.to_numeric(df1["TRDPRC_1"], errors="coerce")).dropna()
            if len(close1) and len(bar_df):
                slope_pct = round(100.0 * (float(close1.iloc[-1]) - float(bar_df["c"].iloc[-1])) / float(bar_df["c"].iloc[-1]), 2)
        ohlc_inspector[nm] = {
            "sector": SECTORS[nm], "ric": C2_MAP[nm], "front_ric": C1_MAP[nm],
            "curve_slope_pct": slope_pct,
            "curve_state": "Backwardation (tight supply)" if (slope_pct is not None and slope_pct > 0) else "Contango (ample supply)",
            "dates": bar_df.index.strftime("%Y-%m-%d").tolist(),
            "open": bar_df["o"].round(3).tolist(), "high": bar_df["h"].round(3).tolist(),
            "low": bar_df["l"].round(3).tolist(), "close": bar_df["c"].round(3).tolist(),
            "ma40": bar_df["ma40"].round(3).tolist(), "ma120": bar_df["ma120"].round(3).tolist(),
        }

    # Weekly equity curves (2016-01-04 .. as_of)
    r_base = r_full_1x.loc[EVAL_START:]
    eq_idx = r_base.index[::5]
    if r_base.index[-1] not in eq_idx:
        eq_idx = eq_idx.append(pd.DatetimeIndex([r_base.index[-1]]))

    payload = {
        "as_of": as_of,
        "window": f"{EVAL_START} to {as_of}",
        "universe_size": len(NAMES),
        "option_iv_universe_size": len(opt_mkts),
        "summary_table": summary_table,
        "book_summary": book_summary,
        "opt_sleeves": opt_sleeves,
        "yearly": yearly,
        "stress_checks": {
            "prefix_max_abs_diff": prefix_max_diff,
            "futures_1x_sharpe": perf_stats(r_fut_1x.loc[EVAL_START:])["sharpe"],
            "futures_2x_sharpe": perf_stats(r_fut_2x.loc[EVAL_START:])["sharpe"],
            "futures_3x_sharpe": perf_stats(r_fut_3x.loc[EVAL_START:])["sharpe"],
            "futures_t2_sharpe": perf_stats(r_fut_t2.loc[EVAL_START:])["sharpe"],
            "full_1x_sharpe": perf_stats(r_full_1x.loc[EVAL_START:])["sharpe"],
            "full_2x_sharpe": perf_stats(r_full_2x.loc[EVAL_START:])["sharpe"],
        },
        "live_option_quotes": live_calls,
        "live_put_quotes": live_puts,
        "ohlc_inspector": ohlc_inspector,
        "curves": {
            "dates": eq_idx.strftime("%Y-%m-%d").tolist(),
            "ew_long": (((1.0 + r_ew.loc[EVAL_START:]).cumprod().reindex(eq_idx)) * 100.0).round(2).tolist(),
            "naive_63d": (((1.0 + r_nv.loc[EVAL_START:]).cumprod().reindex(eq_idx)) * 100.0).round(2).tolist(),
            "futures_core": (((1.0 + r_fut_1x.loc[EVAL_START:]).cumprod().reindex(eq_idx)) * 100.0).round(2).tolist(),
            "full_strategy": (((1.0 + r_full_1x.loc[EVAL_START:]).cumprod().reindex(eq_idx)) * 100.0).round(2).tolist(),
        },
    }
    out_path.with_suffix(".tmp").write_text(json.dumps(payload, allow_nan=False) + "\n")
    out_path.with_suffix(".tmp").replace(out_path)
    full_row = summary_table[-1]
    print(
        f"Wrote {out_path} ({out_path.stat().st_size:,} bytes) | "
        f"Full Sh={full_row['full_sharpe']:+.3f} (@2x={full_row['full_2x_sharpe']:+.3f}, IS={full_row['is_sharpe']:+.3f}, OOS={full_row['oos_sharpe']:+.3f}) | "
        f"CAGR={full_row['cagr']:+.2f}% Vol={full_row['vol']:.2f}% MDD={full_row['mdd']:+.1f}% | "
        f"Prefix diff={prefix_max_diff:.10f}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from-cache", type=Path, required=True)
    args = ap.parse_args()
    build_study(args.from_cache, Path(__file__).with_name("lseg_study.json"))


if __name__ == "__main__":
    main()
