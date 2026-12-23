# -*- coding: utf-8 -*-
"""筹码/情绪实验：买入者成本（VWAP）与获利盘比例对后市的预测力。

要检验的三个假设：
  H1 「N 天内买的人不亏了，他们会留下吗」→ 上穿 VWAP_N 后，5/10/20 日收益是否为正
  H2 「亏了很久的人解套想离场，该卖」  → 上穿 VWAP_120/250 后，5/10/20 日收益是否为负
  H3 「获利盘比例」是否有预测力        → 按获利盘比例分档，看未来 20 日收益

指标：
  VWAP_N   = Σ(close×volume, N) / Σ(volume, N)     —— N 日内买入者的平均成本
  获利盘比例 = 过去 250 日中，当日收盘 < 现价的那些交易日的成交量占比
             （近似筹码分布，未做换手衰减，见 spec.md 局限）

用法（仓库根目录）:
  python3 experiments/2026-12-23_chip-sentiment/scripts/chip_test.py
  python3 ... --limit 50
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
OUT = ROOT / "experiments/2026-12-23_chip-sentiment"
DATA = ROOT / "data"


def vwap(close: pd.Series, vol: pd.Series, n: int) -> pd.Series:
    pv = close * vol
    return pv.rolling(n).sum() / vol.rolling(n).sum().replace(0, np.nan)


def cross_up(close: pd.Series, line: pd.Series) -> np.ndarray:
    above = (close > line).to_numpy()
    prev = np.concatenate([[False], above[:-1]])
    return above & ~prev


def profit_ratio(close: np.ndarray, vol: np.ndarray, win: int = 250) -> np.ndarray:
    """每个交易日，过去 win 日中成本低于现价的成交量占比（0~1）。"""
    n = len(close)
    out = np.full(n, np.nan)
    for t in range(win, n):
        c = close[t - win:t]
        v = vol[t - win:t]
        tot = v.sum()
        if tot > 0:
            out[t] = v[c < close[t]].sum() / tot
    return out


def forward_ret(close: np.ndarray, t: int, h: int) -> float:
    if t + h >= len(close):
        return np.nan
    return (close[t + h] / close[t] - 1) * 100


def summarize(vals: list[float]) -> dict:
    a = np.asarray([v for v in vals if v == v])
    if len(a) == 0:
        return {"n": 0}
    return {"n": int(len(a)), "mean": round(float(a.mean()), 3),
            "median": round(float(np.median(a)), 3),
            "win_pct": round(float((a > 0).mean() * 100), 1),
            "p25": round(float(np.percentile(a, 25)), 2),
            "p75": round(float(np.percentile(a, 75)), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=str(ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--horizons", default="5,10,20")
    a = ap.parse_args()
    hs = [int(x) for x in a.horizons.split(",")]

    pool = pd.read_csv(a.pool, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    if a.limit:
        pool = pool.head(a.limit)

    # H1/H2：上穿 VWAP_N 后的收益
    vwap_windows = [10, 20, 60, 120, 250]
    cross_res = {n: {h: [] for h in hs} for n in vwap_windows}
    # H3：获利盘比例分档后的收益
    pr_bins = [(0.0, 0.1), (0.1, 0.3), (0.3, 0.7), (0.7, 0.9), (0.9, 1.01)]
    pr_res = {f"{lo:.1f}-{hi:.1f}": {h: [] for h in hs} for lo, hi in pr_bins}
    # 组合：上穿 VWAP20（买）后，直到上穿 VWAP250（卖）的持仓与收益
    combo = {"days": [], "ret": [], "open": 0}

    used = 0
    for _, row in pool.iterrows():
        code = row["code"]
        s = ("sh" if code.startswith("6") else "sz") + code
        fs = sorted(DATA.glob(f"a_{s}_daily_none_*.csv"))
        if not fs:
            continue
        d = pd.read_csv(fs[-1])
        if len(d) < 300:
            continue
        close = pd.Series(d["close"].to_numpy(), index=pd.to_datetime(d["date"]))
        vol = pd.Series(d["volume"].to_numpy(), index=close.index)
        c = close.to_numpy()
        used += 1

        vw = {n: vwap(close, vol, n) for n in vwap_windows}
        for n in vwap_windows:
            ev = np.where(cross_up(close, vw[n]))[0]
            for t in ev:
                for h in hs:
                    r = forward_ret(c, t, h)
                    if r == r:
                        cross_res[n][h].append(r)

        pr = profit_ratio(c, vol.to_numpy(), 250)
        for t in range(len(c)):
            if not (pr[t] == pr[t]):
                continue
            for lo, hi in pr_bins:
                if lo <= pr[t] < hi:
                    for h in hs:
                        r = forward_ret(c, t, h)
                        if r == r:
                            pr_res[f"{lo:.1f}-{hi:.1f}"][h].append(r)
                    break

        # 组合：上穿 VWAP20 买 → 上穿 VWAP250 卖
        e_in = np.where(cross_up(close, vw[20]))[0]
        e_out = np.where(cross_up(close, vw[250]))[0]
        if len(e_in) and len(e_out):
            i = 0
            while i < len(e_in):
                t = e_in[i]
                j = int(np.searchsorted(e_out, t, side="right"))
                if j >= len(e_out):
                    combo["open"] += 1
                    break
                s2 = e_out[j]
                combo["days"].append(int(s2 - t))
                combo["ret"].append((c[s2] / c[t] - 1) * 100)
                i = int(np.searchsorted(e_in, s2, side="right"))

    out = {"meta": {"stocks": used, "horizons": hs,
                    "vwap_def": "Σ(close×volume,N)/Σ(volume,N)",
                    "profit_ratio_def": "过去250日中 close<现价 的成交量占比（未做换手衰减）"},
           "H1_H2_cross_vwap": {}, "H3_profit_ratio": {}, "combo_buy20_sell250": {}}

    print(f"样本股票 {used} 只\n")
    print("=== H1/H2：上穿 VWAP_N 后的收益（%，N 日买入者成本线）===")
    for n in vwap_windows:
        out["H1_H2_cross_vwap"][f"VWAP{n}"] = {}
        line = f"VWAP{n:3d} 上穿："
        for h in hs:
            st = summarize(cross_res[n][h])
            out["H1_H2_cross_vwap"][f"VWAP{n}"][f"d{h}"] = st
            if st["n"]:
                line += f"  {h}日 n={st['n']:5d} 均值{st['mean']:+6.2f} 中位{st['median']:+6.2f} 胜率{st['win_pct']:5.1f}% |"
        print(line)

    print("\n=== H3：获利盘比例分档后的收益（%）===")
    for b, dd in pr_res.items():
        out["H3_profit_ratio"][b] = {}
        line = f"获利盘 {b}："
        for h in hs:
            st = summarize(dd[h])
            out["H3_profit_ratio"][b][f"d{h}"] = st
            if st["n"]:
                line += f"  {h}日 均值{st['mean']:+6.2f} 中位{st['median']:+6.2f} 胜率{st['win_pct']:5.1f}% |"
        print(line + f"  (n={len(dd[hs[-1]])})")

    cr, cd = np.array(combo["ret"]), np.array(combo["days"])
    out["combo_buy20_sell250"] = {
        "n": int(len(cr)), "open": combo["open"],
        "days_mean": round(float(cd.mean()), 2) if len(cd) else None,
        "days_median": float(np.median(cd)) if len(cd) else None,
        "ret_mean": round(float(cr.mean()), 3) if len(cr) else None,
        "ret_median": round(float(np.median(cr)), 3) if len(cr) else None,
        "win_pct": round(float((cr > 0).mean() * 100), 1) if len(cr) else None}
    print(f"\n=== 组合：上穿VWAP20买 → 上穿VWAP250卖 ===")
    print(out["combo_buy20_sell250"])

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已保存 {OUT/'results.json'}")


if __name__ == "__main__":
    main()
