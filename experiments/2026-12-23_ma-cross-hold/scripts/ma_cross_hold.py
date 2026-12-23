# -*- coding: utf-8 -*-
"""中期策略实验：买在「上穿 MA10」，卖在「上穿 MA20 / MA30」，统计持仓天数。

口径：
  - 上穿 = 前一交易日 close <= MA 且当日 close > MA（严格穿越，不含相等）
  - 入场后持仓期间出现的新入场信号**忽略**（不重复开仓）
  - 出场取入场日**之后**的首个上穿事件（持仓 >= 1 个交易日，规避 T+1 不可当日卖出）
  - 持仓天数 = 出场日索引 − 入场日索引（交易日计，非自然日）
  - 窗口结束仍未出场的记为「未了结」，单独统计，不进入均值/中位数

用法（仓库根目录）:
  python3 experiments/2026-12-23_ma-cross-hold/scripts/ma_cross_hold.py
  python3 ... --pool experiments/2026-12-22_midlong-momentum/pool.csv --limit 50
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
OUT = ROOT / "experiments/2026-12-23_ma-cross-hold"
DATA = ROOT / "data"


def cross_up(close: pd.Series, ma: pd.Series) -> np.ndarray:
    above = (close > ma).to_numpy()
    prev = np.concatenate([[False], above[:-1]])
    return above & ~prev


def holds_for_stock(close: pd.Series, exit_ma: int) -> tuple[list[int], int, list[dict]]:
    """返回 (持仓天数列表, 未了结次数, 事件明细)。"""
    c = close.dropna()
    if len(c) < 60:
        return [], 0, []
    ma10 = c.rolling(10).mean()
    maX = c.rolling(exit_ma).mean()
    e_in = cross_up(c, ma10)
    e_out = cross_up(c, maX)
    idx = np.arange(len(c))
    ent, ext = idx[e_in], idx[e_out]
    if len(ent) == 0 or len(ext) == 0:
        return [], 0, []
    dates = c.index.to_numpy()
    px = c.to_numpy()
    holds, events, open_cnt = [], [], 0
    i = 0
    while i < len(ent):
        t = ent[i]
        j = int(np.searchsorted(ext, t, side="right"))   # 出场必须晚于入场日
        if j >= len(ext):
            open_cnt += 1
            break
        s = ext[j]
        holds.append(int(s - t))
        events.append({"entry": str(dates[t])[:10], "exit": str(dates[s])[:10],
                       "days": int(s - t),
                       "entry_px": round(float(px[t]), 3), "exit_px": round(float(px[s]), 3),
                       "ret_pct": round((float(px[s]) / float(px[t]) - 1) * 100, 2)})
        i = int(np.searchsorted(ent, s, side="right"))   # 持仓期间的入场信号忽略
    return holds, open_cnt, events


def stats(holds: list[int]) -> dict:
    if not holds:
        return {}
    a = np.asarray(holds)
    return {
        "n": int(len(a)),
        "mean": round(float(a.mean()), 2),
        "median": float(np.median(a)),
        "p25": float(np.percentile(a, 25)),
        "p75": float(np.percentile(a, 75)),
        "p90": float(np.percentile(a, 90)),
        "min": int(a.min()), "max": int(a.max()),
        "le5_pct": round(float((a <= 5).mean() * 100), 1),
        "le10_pct": round(float((a <= 10).mean() * 100), 1),
        "le20_pct": round(float((a <= 20).mean() * 100), 1),
        "gt60_pct": round(float((a > 60).mean() * 100), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=str(ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--detail", action="store_true", help="导出每笔事件明细")
    a = ap.parse_args()

    pool = pd.read_csv(a.pool, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    if a.limit:
        pool = pool.head(a.limit)

    res = {20: {"holds": [], "open": 0, "events": []},
           30: {"holds": [], "open": 0, "events": []}}
    used, yearly = 0, {20: {}, 30: {}}
    for _, row in pool.iterrows():
        code = row["code"]
        s = ("sh" if code.startswith("6") else "sz") + code
        fs = sorted(DATA.glob(f"a_{s}_daily_none_*.csv"))
        if not fs:
            continue
        d = pd.read_csv(fs[-1])
        if len(d) < 200:
            continue
        close = pd.Series(d["close"].to_numpy(), index=pd.to_datetime(d["date"]))
        used += 1
        for m in (20, 30):
            h, op, ev = holds_for_stock(close, m)
            res[m]["holds"].extend(h)
            res[m]["open"] += op
            for e in ev:
                e["code"] = code
                y = e["entry"][:4]
                yearly[m].setdefault(y, []).append(e["days"])
            res[m]["events"].extend(ev)

    out = {"meta": {"stocks": used, "window": "数据覆盖区间（约 2022-09 ~ 2026-12）",
                    "rule_in": "close 上穿 MA10", "rule_out": "close 上穿 MA20 或 MA30（分别统计）",
                    "note": "持仓期忽略新入场信号；出场须晚于入场日；未了结不计入均值"},
           "results": {}}
    for m in (20, 30):
        st = stats(res[m]["holds"])
        st["open_trades"] = res[m]["open"]
        st["by_year"] = {y: {"n": len(v), "mean": round(float(np.mean(v)), 2),
                             "median": float(np.median(v))}
                         for y, v in sorted(yearly[m].items())}
        out["results"][f"MA{m}"] = st
        print(f"\n=== 卖出条件：上穿 MA{m} ===")
        print(f"样本 {st['n']} 笔（{used} 只）｜未了结 {st['open_trades']} 笔")
        print(f"平均 {st['mean']} 天｜中位 {st['median']} 天｜"
              f"P25 {st['p25']} / P75 {st['p75']} / P90 {st['p90']}｜最短 {st['min']} 最长 {st['max']}")
        print(f"≤5 天 {st['le5_pct']}%｜≤10 天 {st['le10_pct']}%｜≤20 天 {st['le20_pct']}%｜>60 天 {st['gt60_pct']}%")
        for y, v in st["by_year"].items():
            print(f"   {y}: n={v['n']:5d}  均值 {v['mean']:6.2f}  中位 {v['median']}")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.detail:
        for m in (20, 30):
            pd.DataFrame(res[m]["events"]).to_csv(OUT / f"events_ma{m}.csv", index=False, encoding="utf-8-sig")
    print(f"\n已保存 {OUT/'results.json'}")


if __name__ == "__main__":
    main()
