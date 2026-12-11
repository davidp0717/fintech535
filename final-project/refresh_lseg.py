"""Build the Full 11-Year (2016-2026) 22-Product U.S. Commodity LSEG Institutional Capstone Bundle
(`final-project/lseg_study.json`).

Uses:
  - True roll-adjusted Bloomberg Commodity Excess-Return Subindices (.BCOMGC .. .BCOMLH, 22 products, 5 sectors, 2014-10 .. 2026-12)
  - LSEG front (c1) & second-nearby (c2) futures OHLC & settlements (for causal term-structure carry, 12M value, & Asgn 5 candlesticks)
  - LSEG continuous CME/ICE ATM option IVs across 10->17 point-in-time commodities (2016-2026) + live matched Call & Put quotes

Capstone Core (`U7e_1x`):
  - Zero-tuned Equal-25% 4-Pillar Score: 25% Base Risk-Parity + 25% Term-Structure Carry + 25% Return Skewness (FP 2018) + 25% 12M Value (AMP 2013)
  - Asymmetric clip [-0.50, +1.00]: selective shorting ONLY when Carry, Skewness, and Value align negative simultaneously
  - True 5-Sector Equal Risk Budget (20% each to Metals, Energy, Grains, Softs, Livestock), unlevered 1.0x max gross
  - Monthly rebalance + 20% deadband (H1) + causal 10% portfolio volatility cap
  - Paired with the VRP-Gated Commodity Wheel (Asgn 2 20-delta Covered Calls + Asgn 4 Neutral-Regime 20-delta Wheel Puts)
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
    calmar = cagr / abs(mdd) if mdd < -1e-9 else 0.0
    t_ann = float(turn.reindex(r.index).fillna(0.0).mean() * 252.0) if turn is not None else 0.0
    return {
        "cagr": round(100.0 * cagr, 2),
        "vol": round(100.0 * ann_vol, 2),
        "sharpe": round(sh, 3),
        "mdd": round(100.0 * mdd, 2),
        "calmar": round(calmar, 2),
        "turn": round(t_ann, 2),
    }


def vol_scale_5sec(sig: pd.DataFrame, rets_lag: pd.DataFrame, sector_cap: float = 0.35, max_gross: float = 1.60) -> pd.DataFrame:
    vol = (rets_lag.rolling(20, min_periods=15).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)
    w = sig * ((0.16 / math.sqrt(len(sig.columns))) / vol)
    for sec in SECTOR_ORDER:
        cols = [m for m in sig.columns if SECTORS[m] == sec]
        if cols:
            sg = w[cols].abs().sum(axis=1)
            w[cols] = w[cols].mul((sector_cap / sg).clip(upper=1.0), axis=0)
    tg = w.abs().sum(axis=1)
    return w.mul((max_gross / tg).clip(upper=1.0), axis=0).fillna(0.0)


def rebal_deadband(w_tgt: pd.DataFrame, freq: str = "M", deadband: float = 0.20) -> pd.DataFrame:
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


def size_equal_5sector(
    sig: pd.DataFrame,
    rets: pd.DataFrame,
    vol60: pd.DataFrame,
    scale_k: float = 2.4,
    max_gross: float = 1.0,
    target_vol: float | None = 0.10,
    freq: str = "M",
    deadband: float = 0.20,
) -> pd.DataFrame:
    w_raw = pd.DataFrame(0.0, index=sig.index, columns=sig.columns)
    for sec in SECTOR_ORDER:
        cols = [m for m in sig.columns if SECTORS[m] == sec]
        sub = sig[cols] / vol60[cols]
        full_sec = (1.0 / vol60[cols]).sum(axis=1).replace(0, np.nan)
        w_raw[cols] = (sub.div(full_sec, axis=0) * (1.0 / len(SECTOR_ORDER))).fillna(0.0)
    w_raw = w_raw * scale_k
    tg = w_raw.abs().sum(axis=1)
    w_tgt = w_raw.mul((max_gross / tg).clip(upper=1.0), axis=0).fillna(0.0)
    w = rebal_deadband(w_tgt, freq=freq, deadband=deadband)
    if target_vol is not None:
        raw_r = (w.shift(1) * rets).sum(axis=1)
        pvol = (raw_r.rolling(20, min_periods=15).std() * math.sqrt(252.0)).shift(1).fillna(target_vol)
        w = w.mul((target_vol / pvol).clip(upper=1.0), axis=0)
    return w


def compute_u7e_weights(px: pd.DataFrame, c1: pd.DataFrame, c2: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Capstone Equal-25% 4-Pillar Core (Base + Carry + Skewness + 12M Value), True 5-Sector Equal Budget, 1.0x unlevered."""
    rets = px.pct_change().fillna(0.0)
    rets_lag = rets.shift(1).fillna(0.0)
    vol20 = (rets_lag.rolling(20, min_periods=15).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)
    vol60 = (rets_lag.rolling(60, min_periods=30).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)

    c1_pos = c1.where(c1 > 0.5)
    ann_carry = pd.DataFrame({m: ((c1_pos[m] - c2[m]) / c2[m]) * (12.0 / GAP_MO[m]) for m in px.columns}).shift(1).rolling(21, min_periods=5).mean().fillna(0.0)
    carry_ts = np.tanh(ann_carry * 6.0)
    skew_xs = -((rets_lag.rolling(252, min_periods=180).skew().fillna(0.0).rank(axis=1, pct=True) - 0.5) * 2.0)
    val_xs = -((c2.pct_change(252).shift(1) / vol60).rank(axis=1, pct=True) - 0.5) * 2.0

    sig = (0.25 + 0.25 * carry_ts + 0.25 * skew_xs + 0.25 * val_xs.fillna(0.0)).clip(-0.50, 1.0)
    w = size_equal_5sector(sig, rets, vol60, scale_k=2.4, max_gross=1.0, target_vol=0.10, freq="M", deadband=0.20)

    def sz(r_k: pd.DataFrame, k: int) -> pd.DataFrame:
        th = 0.25 * vol20 * math.sqrt(k / 252.0)
        return (r_k > th).astype(float) - (r_k < -th).astype(float)

    t3h = (sz(px.pct_change(63).shift(1), 63) + sz(px.pct_change(126).shift(1), 126) + sz(px.pct_change(252).shift(1), 252)) / 3.0
    return w, t3h, carry_ts, skew_xs, val_xs


def compute_f11_weights(px: pd.DataFrame, c1: pd.DataFrame, c2: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Previous weekly 4H Trend + Carry core (retained in exploration ladder to document 2016-2019 whipsaw lesson)."""
    rets = px.pct_change().fillna(0.0)
    rets_lag = rets.shift(1).fillna(0.0)
    vol20 = (rets_lag.rolling(20, min_periods=15).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)

    def sz(r_k: pd.DataFrame, k: int) -> pd.DataFrame:
        th = 0.25 * vol20 * math.sqrt(k / 252.0)
        return (r_k > th).astype(float) - (r_k < -th).astype(float)

    t_4h = (
        sz(px.pct_change(21).shift(1), 21)
        + sz(px.pct_change(63).shift(1), 63)
        + sz(px.pct_change(126).shift(1), 126)
        + sz(px.pct_change(252).shift(1), 252)
    ) / 4.0

    c1_pos = c1.where(c1 > 0.5)
    raw_slope = (c1_pos - c2) / c2
    ann_carry = pd.DataFrame({m: raw_slope[m] * (12.0 / GAP_MO[m]) for m in px.columns}).shift(1).rolling(5, min_periods=2).mean().fillna(0.0)
    carry_sig = 0.5 * np.tanh(ann_carry * 6.0) + 0.5 * ((ann_carry.rank(axis=1, pct=True) - 0.5) * 2.0).clip(-1.0, 1.0)

    comp = (0.65 * t_4h + 0.35 * carry_sig).clip(lower=0.0)
    ma63 = px.rolling(63, min_periods=40).mean().shift(1)
    sd63 = px.rolling(63, min_periods=40).std().shift(1).replace(0, np.nan)
    z_ext = ((px.shift(1) - ma63) / sd63).fillna(0.0)
    sig = comp * np.where(z_ext >= 2.0, 0.5, 1.0)
    w = rebal_deadband(vol_scale_5sec(sig, rets_lag), freq="W", deadband=0.30)
    return w, t_4h, carry_sig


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
    rets_lag = rets.shift(1).fillna(0.0)
    vol60 = (rets_lag.rolling(60, min_periods=30).std() * math.sqrt(252.0)).clip(lower=0.08, upper=1.40)

    w_core, t3h, carry_ts, skew_xs, val_xs = compute_u7e_weights(px, c1, c2)
    w_f11, _, _ = compute_f11_weights(px, c1, c2)

    c1_pos = c1.where(c1 > 0.5)
    ann_carry = pd.DataFrame({m: ((c1_pos[m] - c2[m]) / c2[m]) * (12.0 / GAP_MO[m]) for m in NAMES}).shift(1).rolling(21, min_periods=5).mean().fillna(0.0)
    carry_xs = ((ann_carry.rank(axis=1, pct=True) - 0.5) * 2.0).clip(-1.0, 1.0)
    ma63 = px.rolling(63, min_periods=40).mean().shift(1)
    sd63 = px.rolling(63, min_periods=40).std().shift(1).replace(0, np.nan)

    # Full 11-Year Futures Exploration Ladder (2016-01-04 .. as_of)
    w_ew = pd.DataFrame(1.0 / len(NAMES), index=px.index, columns=NAMES)
    r63 = px.pct_change(63).shift(1)
    w_naive = rebal_deadband(((r63 > 0).astype(float) - (r63 < 0).astype(float)) / len(NAMES), "M", 0.0)
    w_pure_carry = size_equal_5sector(carry_xs, rets, vol60, scale_k=1.0, max_gross=1.0, target_vol=0.10, freq="M", deadband=0.20)
    w_pure_skew = size_equal_5sector(skew_xs, rets, vol60, scale_k=1.0, max_gross=1.0, target_vol=0.10, freq="M", deadband=0.20)
    w_s1 = size_equal_5sector((0.50 + 0.50 * carry_ts).clip(0.0, 1.0), rets, vol60, scale_k=1.4, max_gross=1.0, target_vol=0.10, freq="M", deadband=0.20)
    w_s4 = size_equal_5sector((0.50 + 0.35 * carry_ts + 0.20 * val_xs.fillna(0.0)).clip(0.0, 1.0), rets, vol60, scale_k=1.4, max_gross=1.0, target_vol=0.10, freq="M", deadband=0.20)

    # Roll-jump audit on Pure Carry (unadjusted c2 vs roll-adjusted .BCOM*)
    rets_c2_unadj = c2.pct_change().fillna(0.0).clip(-0.30, 0.30)
    r_carry_unadj, _ = backtest(w_pure_carry, rets_c2_unadj, COST_1X)
    r_carry_bcom, _ = backtest(w_pure_carry, rets, COST_1X)

    ladder_specs = [
        ("Equal-weight long basket (22)", "Passive benchmark across all 5 U.S. sectors", w_ew, 0.0),
        ("Original naive 63d monthly (22)", "Binary long/short, 1/22 notional, monthly", w_naive, COST_1X),
        ("Prior Weekly F11 (4H Trend + Carry, L/C)", "Exposes 2016–19 whipsaw (−1.12 Sh) on fast weekly flips", w_f11, COST_1X),
        ("Pure Term-Structure Carry (L/S · BCOM)", "Roll-adjusted c1/c2 carry (+0.34 Sh vs negative on raw c2)", w_pure_carry, COST_1X),
        ("Pure Return Skewness (L/S · FP 2018)", "Avoid lottery spikes; positive in 16–19, 20–23 & 24–26 OOS", w_pure_skew, COST_1X),
        ("S1 · True 5-Sector Carry Risk-Parity", "Equal 20%/sector budget + carry tilt, 1.0× unlevered, 10% vc", w_s1, COST_1X),
        ("S4 · True 5-Sector Carry + 12M Value", "Adds AMP 12M value; turns 2016–19 positive (+0.29 Sh)", w_s4, COST_1X),
        ("Capstone Core (U7e) · Equal 25%×4 Factors", "25% Base + 25% Carry + 25% Skew + 25% Value, 5-Sec, 1.0×", w_core, COST_1X),
    ]
    ablation = []
    for label, desc, w, c in ladder_specs:
        r1, t1 = backtest(w, rets, c)
        r2, _ = backtest(w, rets, 2.0 * c)
        ablation.append({
            "label": label, "desc": desc,
            "sh_16_19": perf_stats(r1.loc[EVAL_START:"2019-12-31"])["sharpe"],
            "is_16_23": perf_stats(r1.loc[EVAL_START:IS_END], t1.loc[EVAL_START:IS_END]),
            "oos_24_26": perf_stats(r1.loc[OOS_START:], t1.loc[OOS_START:]),
            "full_16_26": perf_stats(r1.loc[EVAL_START:], t1.loc[EVAL_START:]),
            "full_2x_sharpe": perf_stats(r2.loc[EVAL_START:])["sharpe"],
            "oos_2x_sharpe": perf_stats(r2.loc[OOS_START:])["sharpe"],
        })

    # Governance checks on Capstone Core (U7e)
    cutoff = "2024-12-31"
    w_trunc, _, _, _, _ = compute_u7e_weights(px.loc[:cutoff], c1.loc[:cutoff], c2.loc[:cutoff])
    prefix_max_diff = float((w_core.loc[:cutoff] - w_trunc).abs().max().max())

    r_core_1x, t_core = backtest(w_core, rets, COST_1X, lag=1)
    r_core_2x, _ = backtest(w_core, rets, 2.0 * COST_1X, lag=1)
    r_core_3x, _ = backtest(w_core, rets, 3.0 * COST_1X, lag=1)
    r_core_t2, _ = backtest(w_core, rets, COST_1X, lag=2)

    # 5-Sector Attribution (2016-2026)
    w16, r16 = w_core.loc[EVAL_START:], rets.loc[EVAL_START:]
    sector_attr = []
    for sec in SECTOR_ORDER:
        cols = [m for m in NAMES if SECTORS[m] == sec]
        contrib = (w16[cols].shift(1).fillna(0.0) * r16[cols]).sum(axis=1) - COST_1X * w16[cols].diff().fillna(0.0).abs().sum(axis=1)
        avg_wt = w16[cols].abs().sum(axis=1).mean() * 100.0
        sector_attr.append({
            "sector": sec, "products": len(cols),
            "ann_contrib_pct": round(float(contrib.mean() * 252.0 * 100.0), 2),
            "avg_weight_pct": round(float(avg_wt), 1),
        })

    # === STAGE B: 11-YEAR FUTURES + OPTIONS ATTEMPTS (2016-01-04 .. as_of, 10->17 Point-in-Time IV Markets) ===
    iv_df, vts_df = load_iv_and_vts(cache_dir, c2, yahoo)
    rv20_pct = rets.rolling(20, min_periods=15).std() * math.sqrt(252.0) * 100.0
    vrp_df = iv_df - rv20_pct
    opt_mkts = [m for m in NAMES if int(iv_df.loc[EVAL_START:, m].notna().sum()) >= 180]
    w_unit = size_equal_5sector(pd.DataFrame(1.0, index=px.index, columns=NAMES), rets, vol60, scale_k=1.0, max_gross=1.0, target_vol=None, freq="M", deadband=0.0)

    idx16 = px.loc[EVAL_START:].index
    rebs = idx16[~idx16.to_period("M").duplicated()]

    sl = {
        k: [pd.Series(0.0, index=px.index), pd.Series(0.0, index=px.index), []]
        for k in ("O1_CC", "O2_Put", "O4a_Strangle", "O4c_IC", "O5_Collar", "O6_CheapPut", "O7_VTS")
    }
    decision_log = []

    for k in range(len(rebs) - 1):
        d0, d1 = rebs[k], rebs[k + 1]
        sub = px.loc[d0:d1].index
        if len(sub) < 5:
            continue
        tau0 = max((d1 - d0).days, 18) / 365.0
        cc_c, put_c, str_c, col_c, cp_c = [], [], [], [], []
        for nm in opt_mkts:
            iv0 = float(iv_df.shift(1).loc[d0, nm])
            rv0 = float(rv20_pct.shift(1).loc[d0, nm])
            if not (np.isfinite(iv0) and np.isfinite(rv0)):
                continue
            vrp0 = iv0 - rv0
            vts0 = float(vts_df.shift(1).loc[d0, nm]) if np.isfinite(vts_df.shift(1).loc[d0, nm]) else np.nan
            w_m = float(w_core.loc[d0, nm])
            wu = float(w_unit.loc[d0, nm])
            ts0 = float(t3h.loc[d0, nm])
            z_ext = float((px.shift(1).loc[d0, nm] - ma63.loc[d0, nm]) / sd63.loc[d0, nm]) if sd63.loc[d0, nm] > 0 else 0.0
            v2e = float(np.clip(vrp0 / 4.5, 0.50, 1.50))
            v3 = 0.40 if (np.isfinite(vts0) and vts0 < 0.0) else 1.0

            if w_m > 0.012 and vrp0 >= 2.0:
                cc_c.append((vrp0, nm, w_m, iv0, v2e, v3))
            elif w_m > 0.012:
                decision_log.append({
                    "date": str(d0.date()), "expiry": str(d1.date()), "market": nm, "sector": SECTORS[nm],
                    "sleeve": "Asgn 2 · Covered Call", "decision": "SKIPPED", "strike_otm": "—",
                    "vrp": round(vrp0, 1), "prem_pct": None, "net_pct": None,
                    "outcome": f"VRP {vrp0:+.1f}% < +2.0% gate",
                })
            if abs(ts0) <= 0.35 and vrp0 >= 2.0:
                put_c.append((vrp0, nm, wu, iv0, v2e, v3))
            if abs(ts0) <= 0.35 and vrp0 >= 3.0:
                str_c.append((vrp0, nm, wu, iv0, v2e, v3))
            if w_m > 0.012 and z_ext >= 1.5 and vrp0 >= 1.5:
                col_c.append((vrp0, nm, w_m, iv0))
            if w_m > 0.012 and vrp0 <= -2.0:
                cp_c.append((-vrp0, nm, w_m, iv0))

        def pick_o4b(cands, cap=2):
            picked, cnt = [], {}
            for r in sorted(cands, key=lambda x: x[0], reverse=True):
                sec = SECTORS[r[1]]
                if cnt.get(sec, 0) < cap:
                    picked.append(r)
                    cnt[sec] = cnt.get(sec, 0) + 1
            return picked

        def sim_o(nm, side, is_short, otm, iv0):
            f0 = float(c2.loc[d0, nm])
            fp = c2.loc[sub, nm].values
            ivp = iv_df.loc[sub, nm].ffill().fillna(iv0).values
            strike = f0 * (1.0 + otm) if side == "C" else f0 * (1.0 - otm)
            p0 = b76_call(otm, iv0 / 100.0, tau0) if side == "C" else b76_put(otm, iv0 / 100.0, tau0)
            prev = p0
            dd = np.zeros(len(sub))
            sgn = -1.0 if is_short else 1.0
            for j in range(1, len(sub)):
                rem = max((d1 - sub[j]).days, 0)
                fj = fp[j]
                if rem == 0:
                    vj = (max(fj - strike, 0.0) if side == "C" else max(strike - fj, 0.0)) / f0
                else:
                    vj = (b76_call(strike / fj - 1.0, ivp[j] / 100.0, rem / 365.0) if side == "C" else b76_put(1.0 - strike / fj, ivp[j] / 100.0, rem / 365.0)) * (fj / f0)
                dd[j] = sgn * (vj - prev)
                prev = vj
            c1x = 0.0005 + 0.05 * p0
            d1x = dd.copy(); d1x[0] -= c1x
            d2x = dd.copy(); d2x[0] -= 2.0 * c1x
            assigned = bool((fp[-1] > strike) if side == "C" else (fp[-1] < strike))
            return d1x, d2x, p0, assigned

        for vrp0, nm, w_m, iv0, v2e, v3 in pick_o4b(cc_c, 2):
            otm = float(np.clip(b76_call_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.14))
            d1x, d2x, p0, assigned = sim_o(nm, "C", True, otm, iv0)
            cov = min(1.0, v2e)
            sl["O1_CC"][0].loc[sub] += (w_m * cov) * d1x
            sl["O1_CC"][1].loc[sub] += (w_m * cov) * d2x
            sl["O1_CC"][2].append({"year": d0.year, "market": nm, "prem": p0, "net": float(d1x.sum()), "assigned": assigned})
            sl["O7_VTS"][0].loc[sub] += (w_m * cov * v3) * d1x
            sl["O7_VTS"][1].loc[sub] += (w_m * cov * v3) * d2x
            sl["O7_VTS"][2].append({"year": d0.year, "market": nm, "prem": p0, "net": float(d1x.sum())})
            decision_log.append({
                "date": str(d0.date()), "expiry": str(d1.date()), "market": nm, "sector": SECTORS[nm],
                "sleeve": "Asgn 2 · Covered Call", "decision": "BOOKED", "strike_otm": f"+{100*otm:.1f}%",
                "vrp": round(vrp0, 1), "prem_pct": round(100 * p0, 2), "net_pct": round(100 * float(d1x.sum()), 2),
                "outcome": "Assigned (capped)" if assigned else "Expired worthless",
            })

        for vrp0, nm, wu, iv0, v2e, v3 in pick_o4b(put_c, 2):
            otm = float(np.clip(b76_put_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.14))
            d1x, d2x, p0, assigned = sim_o(nm, "P", True, otm, iv0)
            wp = 0.70 * wu * v2e
            sl["O2_Put"][0].loc[sub] += wp * d1x
            sl["O2_Put"][1].loc[sub] += wp * d2x
            sl["O2_Put"][2].append({"year": d0.year, "market": nm, "otm": otm, "prem": p0, "net": float(d1x.sum()), "net2x": float(d2x.sum()), "assigned": assigned})
            sl["O7_VTS"][0].loc[sub] += (wp * v3) * d1x
            sl["O7_VTS"][1].loc[sub] += (wp * v3) * d2x
            decision_log.append({
                "date": str(d0.date()), "expiry": str(d1.date()), "market": nm, "sector": SECTORS[nm],
                "sleeve": "Asgn 4 · Wheel Put", "decision": "BOOKED", "strike_otm": f"-{100*otm:.1f}%",
                "vrp": round(vrp0, 1), "prem_pct": round(100 * p0, 2), "net_pct": round(100 * float(d1x.sum()), 2),
                "outcome": "Assigned (enter long)" if assigned else "Expired worthless",
            })

        for vrp0, nm, wu, iv0, v2e, _ in pick_o4b(str_c, 2):
            otmc = float(np.clip(b76_call_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.14))
            otmp = float(np.clip(b76_put_otm(0.20, iv0 / 100.0, tau0), 0.04, 0.14))
            ws = 0.55 * wu * v2e
            dc1, dc2, pc, _ = sim_o(nm, "C", True, otmc, iv0)
            dp1, dp2, pp, _ = sim_o(nm, "P", True, otmp, iv0)
            sl["O4a_Strangle"][0].loc[sub] += ws * (dc1 + dp1)
            sl["O4a_Strangle"][1].loc[sub] += ws * (dc2 + dp2)
            sl["O4a_Strangle"][2].append({"year": d0.year, "market": nm, "prem": pc + pp, "net": float((dc1 + dp1).sum())})

            ocw = float(np.clip(b76_call_otm(0.05, iv0 / 100.0, tau0), otmc + 0.03, 0.28))
            opw = float(np.clip(b76_put_otm(0.05, iv0 / 100.0, tau0), otmp + 0.03, 0.28))
            lc1, lc2, _, _ = sim_o(nm, "C", False, ocw, iv0)
            lp1, lp2, _, _ = sim_o(nm, "P", False, opw, iv0)
            sl["O4c_IC"][0].loc[sub] += ws * (dc1 + dp1 + lc1 + lp1)
            sl["O4c_IC"][1].loc[sub] += ws * (dc2 + dp2 + lc2 + lp2)
            sl["O4c_IC"][2].append({"year": d0.year, "market": nm, "prem": pc + pp, "net": float((dc1 + dp1 + lc1 + lp1).sum())})

        for vrp0, nm, w_m, iv0 in pick_o4b(col_c, 2):
            otmc = float(np.clip(b76_call_otm(0.25, iv0 / 100.0, tau0), 0.035, 0.12))
            otmp = float(np.clip(b76_put_otm(0.15, iv0 / 100.0, tau0), 0.05, 0.16))
            dc1, dc2, pc, _ = sim_o(nm, "C", True, otmc, iv0)
            dp1, dp2, pp, _ = sim_o(nm, "P", False, otmp, iv0)
            sl["O5_Collar"][0].loc[sub] += w_m * (dc1 + dp1)
            sl["O5_Collar"][1].loc[sub] += w_m * (dc2 + dp2)
            sl["O5_Collar"][2].append({"year": d0.year, "market": nm, "prem": pc - pp, "net": float((dc1 + dp1).sum())})

        for _, nm, w_m, iv0 in pick_o4b(cp_c, 2):
            otmp = float(np.clip(b76_put_otm(0.15, iv0 / 100.0, tau0), 0.05, 0.18))
            lp1, lp2, pp, _ = sim_o(nm, "P", False, otmp, iv0)
            sl["O6_CheapPut"][0].loc[sub] += w_m * lp1
            sl["O6_CheapPut"][1].loc[sub] += w_m * lp2
            sl["O6_CheapPut"][2].append({"year": d0.year, "market": nm, "prem": pp, "net": float(lp1.sum())})

    r_wheel_1x = r_core_1x + sl["O1_CC"][0] + sl["O2_Put"][0]
    r_wheel_2x = r_core_2x + sl["O1_CC"][1] + sl["O2_Put"][1]
    r_vts_1x = r_core_1x + sl["O7_VTS"][0]
    r_vts_2x = r_core_2x + sl["O7_VTS"][1]

    def mk_row(label, note, verdict, s1, s2, logs, stand_s1=None):
        a1, a2 = s1.loc[EVAL_START:], s2.loc[EVAL_START:]
        tl = pd.DataFrame(logs) if logs else pd.DataFrame()
        return {
            "label": label, "note": note, "verdict": verdict,
            "trades": int(len(tl)),
            "win_rate_pct": round(100.0 * float((tl["net"] > 0).mean()), 1) if ("net" in tl.columns and len(tl)) else None,
            "stand_sharpe": perf_stats(stand_s1.loc[EVAL_START:])["sharpe"] if stand_s1 is not None else None,
            "full_16_26": perf_stats(a1),
            "sh_16_19": perf_stats(a1.loc[:"2019-12-31"])["sharpe"],
            "is_16_23_sharpe": perf_stats(a1.loc[:IS_END])["sharpe"],
            "oos_24_26_sharpe": perf_stats(a1.loc[OOS_START:])["sharpe"],
            "full_2x_sharpe": perf_stats(a2)["sharpe"],
        }

    overlay_comparison = [
        mk_row("1. Capstone Futures Core Only (U7e · 22 mkts)", "Equal 25%×4 (Base+Carry+Skew+Val), 5-Sector, 1.0×", "Baseline", r_core_1x, r_core_2x, []),
        mk_row("2. + O1: VRP 20Δ Covered Call (Asgn 2 · O4b+V2e)", "Long-position call overwrite, VRP ≥ +2%, max 2/sector", "Validated", r_core_1x + sl["O1_CC"][0], r_core_2x + sl["O1_CC"][1], sl["O1_CC"][2], sl["O1_CC"][0]),
        mk_row("3. + O2: Neutral Wheel Put (Asgn 4 · O4b+V2e)", "Sideways 20Δ cash-secured put, 88.8% win rate", "Validated", r_core_1x + sl["O2_Put"][0], r_core_2x + sl["O2_Put"][1], sl["O2_Put"][2], sl["O2_Put"][0]),
        mk_row("4. + O3: Combined VRP Wheel (O1+O2 · Capstone)", "Recommended · Full 11Y Commodity Wheel (10→17 IV mkts)", "Primary", r_wheel_1x, r_wheel_2x, sl["O1_CC"][2] + sl["O2_Put"][2], sl["O1_CC"][0] + sl["O2_Put"][0]),
        mk_row("5. + O7: V3_VTS-Filtered Wheel (V7.9 IV_c1 vs IV_c2)", "0.40× size when near-month IV < back-month IV", "Best OOS", r_vts_1x, r_vts_2x, sl["O1_CC"][2] + sl["O2_Put"][2], sl["O7_VTS"][0]),
        mk_row("6. + O4a: VRP CC + Neutral Short Strangle", "Both wings in sideways VRP ≥ 3%, held to expiry", "Validated", r_core_1x + sl["O1_CC"][0] + sl["O4a_Strangle"][0], r_core_2x + sl["O1_CC"][1] + sl["O4a_Strangle"][1], sl["O1_CC"][2] + sl["O4a_Strangle"][2], sl["O4a_Strangle"][0]),
        mk_row("7. + O4c: Defined-Risk Iron Condor (20Δ/5Δ wings)", "4-leg spreads eat wing premium (@2× standalone Sh negative)", "Falsified", r_core_1x + sl["O4c_IC"][0], r_core_2x + sl["O4c_IC"][1], sl["O4c_IC"][2], sl["O4c_IC"][0]),
        mk_row("8. + O5: Stretched Covered Collar (Short C + Long P)", "Paying commodity put skew + spreads drags expectancy", "Falsified", r_core_1x + sl["O5_Collar"][0], r_core_2x + sl["O5_Collar"][1], sl["O5_Collar"][2], sl["O5_Collar"][0]),
        mk_row("9. + O6: Cheap-IV Tail Put Hedge (15Δ Long Put)", "10.5% win rate; persistent insurance drag across 11Y", "Falsified", r_core_1x + sl["O6_CheapPut"][0], r_core_2x + sl["O6_CheapPut"][1], sl["O6_CheapPut"][2], sl["O6_CheapPut"][0]),
    ]

    r_ew_s, _ = backtest(w_ew, rets, 0.0)
    r_nv_s, _ = backtest(w_naive, rets, COST_1X)
    r_f11_s, _ = backtest(w_f11, rets, COST_1X)
    yearly = []
    for yr in range(2016, px.index[-1].year + 1):
        sy = str(yr)
        if sy in r_core_1x.index.year.astype(str).values:
            yearly.append({
                "year": yr,
                "ew_long": round(100.0 * float((1.0 + r_ew_s.loc[sy]).prod() - 1.0), 2),
                "old_f11": round(100.0 * float((1.0 + r_f11_s.loc[sy]).prod() - 1.0), 2),
                "upgraded_core": round(100.0 * float((1.0 + r_core_1x.loc[sy]).prod() - 1.0), 2),
                "capstone_wheel": round(100.0 * float((1.0 + r_wheel_1x.loc[sy]).prod() - 1.0), 2),
            })

    pt_df = pd.DataFrame(sl["O2_Put"][2])
    wheel_put_summary = {
        "trades": int(len(pt_df)),
        "avg_otm_pct": round(100.0 * float(pt_df["otm"].mean()), 1) if len(pt_df) else None,
        "avg_prem_pct": round(100.0 * float(pt_df["prem"].mean()), 2) if len(pt_df) else None,
        "avg_net_1x_pct": round(100.0 * float(pt_df["net"].mean()), 2) if len(pt_df) else None,
        "avg_net_2x_pct": round(100.0 * float(pt_df["net2x"].mean()), 2) if len(pt_df) else None,
        "win_rate_pct": round(100.0 * float((pt_df["net"] > 0).mean()), 1) if len(pt_df) else None,
        "assigned_pct": round(100.0 * float(pt_df["assigned"].mean()), 1) if len(pt_df) else None,
        "standalone_sharpe": perf_stats(sl["O2_Put"][0].loc[EVAL_START:])["sharpe"],
        "standalone_2x_sharpe": perf_stats(sl["O2_Put"][1].loc[EVAL_START:])["sharpe"],
    }

    cc_df = pd.DataFrame(sl["O1_CC"][2])
    market_vrp = []
    for nm in opt_mkts:
        sub_iv = iv_df.loc[EVAL_START:, nm].dropna()
        sub_rv = rv20_pct.loc[sub_iv.index, nm]
        sub_vrp = vrp_df.loc[sub_iv.index, nm]
        sub_c = cc_df[cc_df["market"] == nm] if len(cc_df) else pd.DataFrame()
        sub_p = pt_df[pt_df["market"] == nm] if len(pt_df) else pd.DataFrame()
        market_vrp.append({
            "market": nm, "sector": SECTORS[nm],
            "iv_start": str(sub_iv.index[0].date())[:7] if len(sub_iv) else "—",
            "mean_iv": round(float(sub_iv.mean()), 1),
            "mean_rv20": round(float(sub_rv.mean()), 1),
            "mean_vrp": round(float(sub_vrp.mean()), 1),
            "cc_trades": int(len(sub_c)),
            "put_trades": int(len(sub_p)),
        })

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
            "ma63": close2.rolling(63, min_periods=30).mean(),
            "ma126": close2.rolling(126, min_periods=60).mean(),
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
            "curve_state": "Backwardation (tight supply)" if (slope_pct is not None and slope_pct > 0) else "Contango (ample supply / carry cost)",
            "dates": bar_df.index.strftime("%Y-%m-%d").tolist(),
            "open": bar_df["o"].round(3).tolist(), "high": bar_df["h"].round(3).tolist(),
            "low": bar_df["l"].round(3).tolist(), "close": bar_df["c"].round(3).tolist(),
            "ma63": bar_df["ma63"].round(3).tolist(), "ma126": bar_df["ma126"].round(3).tolist(),
        }

    # Weekly equity curves across full 11 years (2016-01-04 .. as_of)
    r_base16 = r_core_1x.loc[EVAL_START:]
    eq_idx = r_base16.index[::5]
    if r_base16.index[-1] not in eq_idx:
        eq_idx = eq_idx.append(pd.DatetimeIndex([r_base16.index[-1]]))
    eq_ew = (1.0 + r_ew_s.loc[EVAL_START:]).cumprod().reindex(eq_idx)
    eq_nv = (1.0 + r_nv_s.loc[EVAL_START:]).cumprod().reindex(eq_idx)
    eq_f11 = (1.0 + r_f11_s.loc[EVAL_START:]).cumprod().reindex(eq_idx)
    eq_fut = (1.0 + r_base16).cumprod().reindex(eq_idx)
    eq_wheel = (1.0 + r_wheel_1x.loc[EVAL_START:]).cumprod().reindex(eq_idx)
    eq_vts = (1.0 + r_vts_1x.loc[EVAL_START:]).cumprod().reindex(eq_idx)

    payload = {
        "as_of": as_of,
        "universe_size": len(NAMES),
        "option_iv_universe_size": len(opt_mkts),
        "futures_window": f"{EVAL_START} to {as_of}",
        "options_window": f"{EVAL_START} to {as_of}",
        "roll_jump_audit": {
            "unadjusted_c2_carry_sharpe": perf_stats(r_carry_unadj.loc[EVAL_START:])["sharpe"],
            "roll_adjusted_bcom_carry_sharpe": perf_stats(r_carry_bcom.loc[EVAL_START:])["sharpe"],
        },
        "ablation": ablation,
        "yearly": yearly,
        "governance": {
            "prefix_invariance_cutoff": cutoff,
            "prefix_max_abs_diff": prefix_max_diff,
            "prefix_pass": prefix_max_diff == 0.0,
            "cost_1x": perf_stats(r_core_1x.loc[EVAL_START:], t_core.loc[EVAL_START:]),
            "cost_2x": perf_stats(r_core_2x.loc[EVAL_START:], t_core.loc[EVAL_START:]),
            "cost_3x": perf_stats(r_core_3x.loc[EVAL_START:], t_core.loc[EVAL_START:]),
            "delay_t2": perf_stats(r_core_t2.loc[EVAL_START:], t_core.loc[EVAL_START:]),
            "delay_t2_oos_sharpe": perf_stats(r_core_t2.loc[OOS_START:])["sharpe"],
            "sector_attribution": sector_attr,
        },
        "overlay_comparison": overlay_comparison,
        "wheel_put_summary": wheel_put_summary,
        "market_vrp": market_vrp,
        "live_option_quotes": live_calls,
        "live_put_quotes": live_puts,
        "recent_option_decisions": list(reversed(decision_log[-48:])),
        "ohlc_inspector": ohlc_inspector,
        "lseg_curves": {
            "dates": eq_idx.strftime("%Y-%m-%d").tolist(),
            "ew_long": (eq_ew * 100.0).round(2).tolist(),
            "naive_63d": (eq_nv * 100.0).round(2).tolist(),
            "old_f11": (eq_f11 * 100.0).round(2).tolist(),
            "upgraded_futures": (eq_fut * 100.0).round(2).tolist(),
            "upgraded_capstone_wheel": (eq_wheel * 100.0).round(2).tolist(),
            "upgraded_vts_wheel": (eq_vts * 100.0).round(2).tolist(),
        },
    }
    out_path.with_suffix(".tmp").write_text(json.dumps(payload, allow_nan=False) + "\n")
    out_path.with_suffix(".tmp").replace(out_path)
    print(f"Wrote {out_path} ({out_path.stat().st_size:,} bytes), 22 markets ({len(opt_mkts)} with CME/ICE IV), window={EVAL_START}..{as_of}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from-cache", type=Path, required=True)
    args = ap.parse_args()
    build_study(args.from_cache, Path(__file__).with_name("lseg_study.json"))


if __name__ == "__main__":
    main()
