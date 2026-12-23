# -*- coding: utf-8 -*-
"""买点 = 基本面 + 获利盘比例，卖点 = 固定持有 N 天，统计盈利概率。

分组（买点条件）：
  all            全部股票日（基准）
  pr10 / pr30    获利盘 < 10% / < 30%
  fund           基本面好：0 < PE_TTM <= 25 且 ROE代理(=PB/PE) >= 0.08
  pr30+fund      超跌 + 基本面好
  pr10+fund      深度超跌 + 基本面好
  pr30+lowPE     超跌 + 低估值（0 < PE <= 20）
  pr30+hiROE     超跌 + 高 ROE 代理（>= 0.12）

持有期：5 / 10 / 20 / 40 / 60 / 90 / 120 个交易日，到期收盘卖出。
胜率口径：**扣费后仍盈利**（单笔收益 > scripts/fees.py 的 COST_BASE），同时给未扣费胜率。

重要偏差：基本面为 2025 年报 + 当前 PE/PB 的**静态快照**，用于历史回测属于 in-sample，
          结论只能看组间相对方向，不代表可实现的实盘收益。

用法:
  python3 experiments/2026-12-23_chip-sentiment/scripts/fund_pr_hold.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))
from fees import COST_BASE

OUT = ROOT / "experiments/2026-12-23_chip-sentiment"
DATA = ROOT / "data"
FEE = COST_BASE
HS = [5, 10, 20, 40, 60, 90, 120]
GROUPS = ["all", "pr10", "pr30", "fund", "pr30+fund", "pr10+fund", "pr30+lowPE", "pr30+hiROE"]
YEAR_GROUPS = ["all", "pr10+fund", "pr30+lowPE"]
YEAR_HS = [20, 60, 90]


def profit_ratio(close: np.ndarray, vol: np.ndarray, win: int = 250) -> np.ndarray:
    out = np.full(len(close), np.nan)
    for t in range(win, len(close)):
        c, v = close[t - win:t], vol[t - win:t]
        tot = v.sum()
        if tot > 0:
            out[t] = v[c < close[t]].sum() / tot
    return out


def stat(vals: list[float]) -> dict:
    a = np.asarray([v for v in vals if v == v])
    if len(a) == 0:
        return {"n": 0}
    return {"n": int(len(a)),
            "win_net": round(float((a > FEE).mean() * 100), 1),
            "win_gross": round(float((a > 0).mean() * 100), 1),
            "median": round(float(np.median(a)), 2),
            "mean": round(float(a.mean()), 2),
            "net_mean": round(float(a.mean() - FEE), 2),
            "p25": round(float(np.percentile(a, 25)), 2),
            "p75": round(float(np.percentile(a, 75)), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=str(ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    pool = pd.read_csv(a.pool, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    pool["roe_proxy"] = pool["pb"] / pool["pe_ttm"].replace(0, np.nan)
    if a.limit:
        pool = pool.head(a.limit)

    res = {g: {h: [] for h in HS} for g in GROUPS}
    year_res = {g: {h: {} for h in YEAR_HS} for g in YEAR_GROUPS}
    used = 0
    fund_cnt = 0
    for _, row in pool.iterrows():
        code = row["code"]
        s = ("sh" if code.startswith("6") else "sz") + code
        fs = sorted(DATA.glob(f"a_{s}_daily_none_*.csv"))
        if not fs:
            continue
        d = pd.read_csv(fs[-1])
        if len(d) < 300:
            continue
        c = d["close"].to_numpy()
        v = d["volume"].to_numpy()
        years = pd.to_datetime(d["date"]).dt.year.to_numpy()
        used += 1

        pe, roe = float(row["pe_ttm"]), float(row["roe_proxy"]) if row["roe_proxy"] == row["roe_proxy"] else np.nan
        is_fund = (0 < pe <= 25) and (roe == roe and roe >= 0.08)
        is_lowpe = 0 < pe <= 20
        is_hiroe = roe == roe and roe >= 0.12
        fund_cnt += int(is_fund)

        pr = profit_ratio(c, v, 250)
        for t in range(len(c)):
            if not (pr[t] == pr[t]):
                continue
            p = pr[t]
            cond = {"all": True, "pr10": p < 0.1, "pr30": p < 0.3, "fund": is_fund,
                    "pr30+fund": p < 0.3 and is_fund, "pr10+fund": p < 0.1 and is_fund,
                    "pr30+lowPE": p < 0.3 and is_lowpe, "pr30+hiROE": p < 0.3 and is_hiroe}
            for h in HS:
                if t + h >= len(c):
                    continue
                r = (c[t + h] / c[t] - 1) * 100
                for g, ok in cond.items():
                    if ok:
                        res[g][h].append(r)
                        if g in YEAR_GROUPS and h in YEAR_HS:
                            year_res[g][h].setdefault(str(years[t]), []).append(r)

    out = {"meta": {"stocks": used, "fund_ok_stocks": fund_cnt, "fee_pct": FEE,
                    "horizons": HS, "win_def": f"单笔收益 > {FEE}% 为胜（扣费后）",
                    "bias": "基本面为当前静态快照，历史回测属 in-sample"},
           "results": {}}
    print(f"样本 {used} 只，其中基本面合格 {fund_cnt} 只")
    print(f"\n=== 扣费后胜率（%），持有 N 天 ===")
    print("组别        | " + " | ".join(f"{h:>2d}日" for h in HS) + " | 样本(20日)")
    for g in GROUPS:
        out["results"][g] = {}
        cells = []
        for h in HS:
            s_ = stat(res[g][h]); out["results"][g][f"d{h}"] = s_
            cells.append(f"{s_['win_net']:5.1f}" if s_["n"] else "    -")
        print(f"{g:11s} | " + " | ".join(cells) + f" | {out['results'][g]['d20']['n']}")

    print(f"\n=== 收益中位数（%）===")
    for g in GROUPS:
        cells = [f"{out['results'][g][f'd{h}']['median']:+6.2f}" if out["results"][g][f"d{h}"]["n"] else "     -" for h in HS]
        print(f"{g:11s} | " + " | ".join(cells))

    print(f"\n=== 平均收益（%，未扣费）===")
    for g in GROUPS:
        cells = [f"{out['results'][g][f'd{h}']['mean']:+6.2f}" if out["results"][g][f"d{h}"]["n"] else "     -" for h in HS]
        print(f"{g:11s} | " + " | ".join(cells))

    out["by_year"] = {}
    print("\n=== 分年扣费后胜率（%）===")
    for g in YEAR_GROUPS:
        out["by_year"][g] = {}
        for h in YEAR_HS:
            yearly = {y: stat(vals) for y, vals in sorted(year_res[g][h].items())}
            out["by_year"][g][f"d{h}"] = yearly
            cells = " | ".join(f"{y}: {s['win_net']:.1f}" for y, s in yearly.items())
            print(f"{g:11s} {h:2d}日 | {cells}")

    (OUT / "fund_pr_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已保存 {OUT/'fund_pr_results.json'}")


if __name__ == "__main__":
    main()
