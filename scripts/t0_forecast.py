# -*- coding: utf-8 -*-
"""盘前 / 收盘后的概率预测：只看「历史上同样条件发生后，接下来怎么走」。

两类问题：
  1. 次日缺口会在哪一档（用 1 年日线，条件 = 今日涨幅分档）
  2. 今天 10:00 之后还会不会继续走强/走弱（用 21 天池内 5 分钟派生的 all_days.csv，
     条件 = 10:00 相对开盘的位置分档）

设计原则：
  - 分档阈值先验给定（涨幅 ±1%/±3%、位置 ±1%/±2%），不按结果挑切点，避免过拟合。
  - 每档都输出样本数，样本 <10 的档标注「薄」，不当作结论。
  - 只给概率，不给点位预测；概率用于「值不值得为某个机会提前建仓」的决策。

用法（仓库根目录）:
  python scripts/t0_forecast.py                       # 用最新交易日
  python scripts/t0_forecast.py --date 2026-12-22     # 指定日期（用当日快照算条件）
  python scripts/t0_forecast.py --no-live             # 只用日线，不抓盘中快照
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
WATCH = ROOT / "state" / "t0_focus_watchlist.csv"
POOL = ROOT / "experiments/2026-12-21_t0-multistock-playbook/all_days.csv"
OUT_DIR = ROOT / "experiments/2026-12-22_forecast-tool"

# 先验分档：今日涨幅
RET_BINS = [-99, -3.0, -1.0, 1.0, 3.0, 99]
RET_LABELS = ["≤−3%（大跌）", "−3~−1%", "−1~+1%（平）", "+1~+3%", "≥+3%（大涨）"]
# 先验分档：10:00 相对开盘
POS_BINS = [-99, -2.0, -1.0, 0.0, 1.0, 2.0, 99]
POS_LABELS = ["≤−2%", "−2~−1%", "−1~0%", "0~+1%", "+1~+2%", "≥+2%"]


def load_daily(code: str) -> pd.DataFrame | None:
    fs = sorted(glob.glob(str(ROOT / f"data/a_*{code}_daily_*.csv")))
    fs = [f for f in fs if "min" not in Path(f).name]
    if not fs:
        return None
    d = pd.read_csv(fs[-1])
    d["date"] = d["date"].astype(str)
    d = d.sort_values("date").reset_index(drop=True)
    d["ret"] = d["close"].pct_change() * 100
    d["ma20"] = d["close"].rolling(20).mean()
    d["ma20_dev"] = (d["close"] / d["ma20"] - 1) * 100
    d["gap"] = (d["open"] / d["close"].shift() - 1) * 100
    d["atr_pct"] = (d["high"] - d["low"]).rolling(14).mean() / d["close"] * 100
    return d


def next_gap_profile(d: pd.DataFrame, today_ret: float, min_n: int = 8) -> dict:
    """条件 = 今日涨幅所在档；统计历史上同档之后，次日缺口的分布。"""
    prev = d["ret"].shift(1)
    gap = d["gap"]
    band = pd.cut([today_ret], RET_BINS, labels=RET_LABELS)[0]
    m = pd.cut(prev, RET_BINS, labels=RET_LABELS) == band
    g = gap[m].dropna()
    if len(g) < min_n:
        return {"band": str(band), "n": int(len(g)), "thin": True}
    return {
        "band": str(band), "n": int(len(g)), "thin": False,
        "gap_mean": round(float(g.mean()), 2),
        "gap_median": round(float(g.median()), 2),
        "p_gap_up12": round(float((g >= 1.2).mean() * 100), 0),
        "p_gap_up05": round(float((g >= 0.5).mean() * 100), 0),
        "p_gap_down05": round(float((g <= -0.5).mean() * 100), 0),
        "p_gap_down125": round(float((g <= -1.25).mean() * 100), 0),
        "gap_q25": round(float(g.quantile(0.25)), 2),
        "gap_q75": round(float(g.quantile(0.75)), 2),
    }


def tail_profile(pool: pd.DataFrame, pos1000: float, min_n: int = 15) -> dict:
    """条件 = 10:00 相对开盘的位置档；统计 10:00 之后到收盘的方向。"""
    p = pool.copy()
    # 10:00 之后相对 10:00 价位的变动（%）
    p["after_1000"] = p["close"] / (p["open"] * (1 + p["c1000_vs_open"] / 100)) * 100 - 100
    band = pd.cut([pos1000], POS_BINS, labels=POS_LABELS)[0]
    m = pd.cut(p["c1000_vs_open"], POS_BINS, labels=POS_LABELS) == band
    x = p.loc[m, "after_1000"].dropna()
    if len(x) < min_n:
        return {"band": str(band), "n": int(len(x)), "thin": True}
    return {
        "band": str(band), "n": int(len(x)), "thin": False,
        "after_mean": round(float(x.mean()), 2),
        "p_up": round(float((x > 0).mean() * 100), 0),
        "p_down": round(float((x < 0).mean() * 100), 0),
        "p_up_05": round(float((x >= 0.5).mean() * 100), 0),
        "p_down_05": round(float((x <= -0.5).mean() * 100), 0),
    }


def live_snapshot(codes: list[str]) -> dict:
    """腾讯 5 分钟：今日开盘、09:35、10:00、最新价。失败返回空 dict。"""
    try:
        import requests
        import urllib3
        urllib3.disable_warnings()
    except Exception:
        return {}
    UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
    out = {}
    for c in codes:
        s = ("sh" if c.startswith("6") else "sz") + c
        try:
            u = (f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/kline/mkline"
                 f"?param={s},m5,,40")
            arr = requests.get(u, headers=UA, timeout=12, verify=False).json()["data"][s]["m5"]
        except Exception:
            continue
        today = [x for x in arr if str(x[0]).startswith(_today_prefix())]
        if not today:
            continue

        def px(hm):
            for x in today:
                if str(x[0])[8:12] == hm:
                    return float(x[2])
            return None

        out[c] = {"open": float(today[0][1]), "c935": px("0935"),
                  "c1000": px("1000"), "last": float(today[-1][2])}
    return out


def _today_prefix() -> str:
    import datetime as dt
    return dt.date.today().strftime("%Y%m%d")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--no-live", action="store_true")
    a = ap.parse_args()

    wl = pd.read_csv(WATCH, encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    snap = {} if a.no_live else live_snapshot(list(wl["code"]))
    pool = pd.read_csv(POOL, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)

    rows = []
    for _, s in wl.iterrows():
        code, name = s["code"], s["name"]
        d = load_daily(code)
        if d is None:
            continue
        hist = d[d["date"] < a.date] if a.date else d
        last = hist.iloc[-1]
        prev_close = float(last["close"])
        lv = snap.get(code)
        # 有实时快照时，「今日涨幅」用现价算（盘前跑则退化为上一交易日涨幅）
        if lv and lv.get("last"):
            today_ret = round((lv["last"] / prev_close - 1) * 100, 2)
            cur = lv["last"]
            src = "live"
        else:
            today_ret = round(float(last["ret"]), 2)
            cur = prev_close
            src = "daily"
        ma20 = float(last["ma20"]) if last["ma20"] == last["ma20"] else None
        dev = round((cur / ma20 - 1) * 100, 2) if ma20 else None
        atr = round(float(last["atr_pct"]), 2) if last["atr_pct"] == last["atr_pct"] else None

        row = {"code": code, "name": name, "prev_close": round(prev_close, 2),
               "px_now": round(cur, 2), "ret_src": src,
               "today_ret": today_ret, "ma20_dev": dev, "atr_pct": atr}
        # 次日缺口（条件 = 今日涨幅）
        ng = next_gap_profile(hist, today_ret)
        row.update({f"next_{k}": v for k, v in ng.items()})
        # 今日 10:00 位置 → 尾盘
        if lv and lv.get("open") and lv.get("c1000"):
            o, c1000 = lv["open"], lv["c1000"]
            row["gap_today"] = round((o / prev_close - 1) * 100, 2)
            row["pos_1000"] = round((c1000 / o - 1) * 100, 2)
            # 用全池样本（273 个股票日），不用单票（21 天太少）
            tp = tail_profile(pool, row["pos_1000"])
            row.update({f"tail_{k}": v for k, v in tp.items()})
        rows.append(row)

    t = pd.DataFrame(rows)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tag = a.date or "latest"
    t.to_csv(OUT_DIR / f"forecast_{tag}.csv", index=False, encoding="utf-8-sig")
    (OUT_DIR / f"forecast_{tag}.json").write_text(
        json.dumps(t.to_dict(orient="records"), ensure_ascii=False, indent=2), encoding="utf-8")

    # 池内汇总：10:00 位置 → 尾盘方向（不分票，样本更足）
    if not a.no_live:
        print("== 池内条件概率：10:00 相对开盘 → 10:00 后到收盘 ==")
        p = pool.copy()
        p["after_1000"] = p["close"] / (p["open"] * (1 + p["c1000_vs_open"] / 100)) * 100 - 100
        for lab in POS_LABELS:
            x = p.loc[pd.cut(p["c1000_vs_open"], POS_BINS, labels=POS_LABELS) == lab, "after_1000"].dropna()
            if len(x) < 5:
                continue
            print(f"  {lab:8s} n={len(x):3d}  均值{np.mean(x):+.2f}%  "
                  f"继续涨{(x > 0).mean() * 100:3.0f}%  涨≥0.5%{(x >= 0.5).mean() * 100:3.0f}%  "
                  f"跌≥0.5%{(x <= -0.5).mean() * 100:3.0f}%")
    print()
    cols = ["code", "name", "today_ret", "ma20_dev", "gap_today", "pos_1000",
            "next_p_gap_up12", "next_p_gap_down125", "tail_p_up", "tail_p_down", "next_n", "tail_n"]
    print(t[[c for c in cols if c in t.columns]].to_string(index=False))
    print(f"\n输出: {OUT_DIR}/forecast_{tag}.csv")


if __name__ == "__main__":
    main()
