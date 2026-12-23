# -*- coding: utf-8 -*-
"""超短期抛压实验：不赌趋势，只问「短期持有者第几天开始卖」。

检验：
  A) 上穿 VWAP5 / VWAP10 / VWAP20 后，持有 1/2/3/5/10 日的收益分布
     —— 找出胜率由正转负的「抛压拐点」
  B) 获利盘比例分档下的超短期收益（<10% / <30% / 30-70% / >90%）
  C) 组合：获利盘 < 30% 且当日上穿 VWAP5（超跌后短期回本）→ 持有 1/2/3/5/10 日

用法（仓库根目录）:
  python3 experiments/2026-12-23_chip-sentiment/scripts/short_horizon.py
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
HS = [1, 2, 3, 5, 10]


def vwap(close: pd.Series, vol: pd.Series, n: int) -> pd.Series:
    return (close * vol).rolling(n).sum() / vol.rolling(n).sum().replace(0, np.nan)


def cross_up(close: pd.Series, line: pd.Series) -> np.ndarray:
    above = (close > line).to_numpy()
    return above & ~np.concatenate([[False], above[:-1]])


def profit_ratio(close: np.ndarray, vol: np.ndarray, win: int = 250) -> np.ndarray:
    out = np.full(len(close), np.nan)
    for t in range(win, len(close)):
        c, v = close[t - win:t], vol[t - win:t]
        tot = v.sum()
        if tot > 0:
            out[t] = v[c < close[t]].sum() / tot
    return out


def st(vals: list[float]) -> dict:
    a = np.asarray([v for v in vals if v == v])
    if len(a) == 0:
        return {"n": 0}
    return {"n": int(len(a)), "mean": round(float(a.mean()), 3),
            "median": round(float(np.median(a)), 3),
            "win": round(float((a > 0).mean() * 100), 1),
            "sum": round(float(a.sum()), 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=str(ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    pool = pd.read_csv(a.pool, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    if a.limit:
        pool = pool.head(a.limit)

    A = {n: {h: [] for h in HS} for n in (5, 10, 20)}
    B = {b: {h: [] for h in HS} for b in ("<10%", "10-30%", "30-70%", "70-90%", ">90%")}
    C = {h: [] for h in HS}          # 获利盘<30% 且上穿 VWAP5
    C_days = []                       # 该组合距上次获利盘<30% 的天数（辅助）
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

        # A：上穿 VWAP_N 后的超短期收益
        for n in (5, 10, 20):
            for t in np.where(cross_up(close, vwap(close, vol, n)))[0]:
                for h in HS:
                    if t + h < len(c):
                        A[n][h].append((c[t + h] / c[t] - 1) * 100)

        # B：获利盘分档
        pr = profit_ratio(c, vol.to_numpy(), 250)
        for t in range(len(c)):
            if not (pr[t] == pr[t]):
                continue
            p = pr[t]
            b = "<10%" if p < 0.1 else "10-30%" if p < 0.3 else "30-70%" if p < 0.7 else "70-90%" if p < 0.9 else ">90%"
            for h in HS:
                if t + h < len(c):
                    B[b][h].append((c[t + h] / c[t] - 1) * 100)

        # C：获利盘<30% 且当日上穿 VWAP5
        ev5 = set(np.where(cross_up(close, vwap(close, vol, 5)))[0].tolist())
        for t in sorted(ev5):
            if pr[t] == pr[t] and pr[t] < 0.3:
                for h in HS:
                    if t + h < len(c):
                        C[h].append((c[t + h] / c[t] - 1) * 100)

    out = {"meta": {"stocks": used, "horizons": HS}, "A_cross_vwap": {}, "B_profit_ratio": {}, "C_oversold_cross5": {}}
    print(f"样本 {used} 只\n=== A：上穿 VWAP_N 后的超短期收益 ===")
    hdr = "窗口  | " + " | ".join(f"{h}日 中位/胜率" for h in HS)
    print(hdr)
    for n in (5, 10, 20):
        out["A_cross_vwap"][f"VWAP{n}"] = {}
        cells = []
        for h in HS:
            s_ = st(A[n][h]); out["A_cross_vwap"][f"VWAP{n}"][f"d{h}"] = s_
            cells.append(f"{s_['median']:+.2f}/{s_['win']}%" if s_["n"] else "-")
        print(f"VWAP{n:2d} | " + " | ".join(cells) + f"  (n={A[n][5].__len__()})")

    print("\n=== B：获利盘分档后的超短期收益 ===")
    for b in B:
        out["B_profit_ratio"][b] = {}
        cells = []
        for h in HS:
            s_ = st(B[b][h]); out["B_profit_ratio"][b][f"d{h}"] = s_
            cells.append(f"{s_['median']:+.2f}/{s_['win']}%" if s_["n"] else "-")
        print(f"{b:7s} | " + " | ".join(cells))

    print("\n=== C：获利盘<30% 且上穿 VWAP5（超跌后短期回本）===")
    for h in HS:
        s_ = st(C[h]); out["C_oversold_cross5"][f"d{h}"] = s_
        print(f"  {h}日：n={s_['n']} 均值 {s_.get('mean')}% 中位 {s_.get('median')}% 胜率 {s_.get('win')}%")

    (OUT / "short_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已保存 {OUT/'short_results.json'}")


if __name__ == "__main__":
    main()
