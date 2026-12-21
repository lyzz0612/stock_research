# -*- coding: utf-8 -*-
"""长窗口实测：用 30/15 分钟线把 601168 / 002156 的规则拉到 128 / 64 个交易日上验证。

为什么用粗粒度：
  新浪 5 分钟线单次最多 1023 根（约 22 个交易日），30 分钟线同样 1023 根 → 128 个交易日，
  15 分钟线 → 64 个交易日。30 分钟的第一根结束于 10:00，正好等于「10:00 反T」的决策点；
  15 分钟的第一根结束于 09:45，代替 09:35（差 10 分钟，已标注）。

用法：
  .venv/bin/python experiments/2026-12-21_intraday-multiwindow/scripts/long_window.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import fees  # noqa: E402

OUT = ROOT / "experiments/2026-12-21_intraday-multiwindow"
STOCKS = {"601168": {"name": "西部矿业", "sector": "sh000819", "short_gap_min": 1.2, "short_935": True,
                     "long_deep": -5.0, "long_shallow": (-1.25, -0.5)},
          "002156": {"name": "通富微电", "sector": "sh000993", "short_gap_min": 1.2, "short_935": True,
                     "long_deep": -5.0, "long_shallow": (-1.25, -0.5)}}
TARGET_ATR, STOP_ATR, GAP_MIN = 0.6, 0.99, 0.003   # 低开修复：止损 开盘×0.99（-1%）
STOP_SHORT, COVER_OFF = 1.03, 0.0                  # 反T：止损 卖出×1.03（+3%），回补价=支撑


def daily(code: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_*{code}_daily_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d = d.sort_values("date").reset_index(drop=True)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - d["close"].shift()).abs(),
                    (d["low"] - d["close"].shift()).abs()], axis=1).max(axis=1)
    d["atr14"] = tr.rolling(14).mean()
    d["prev_close"] = d["close"].shift()
    d["sup"] = d[["low"]].assign(piv=2 * d["prev_close"] - d["high"]).apply(
        lambda r: max(r["low"], r["piv"]), axis=1)
    return d


def idx(sym: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_{sym}_index_daily_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d = d.sort_values("date").reset_index(drop=True)
    d["ret1"] = d["close"].pct_change() * 100
    return d[["date", "ret1"]]


def m5(code: str, scale: int) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_*{code}_min{scale}_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d["hm"] = d["hm"].astype(str)
    return d.sort_values(["date", "hm"]).reset_index(drop=True)


def sim_short(bar_all: pd.DataFrame, open_px: float, sup: float) -> dict:
    """10:00 反T：第一根 30 分钟（结束 10:00）跌破开盘价，卖出，按规则止损/回补。"""
    b0 = bar_all.iloc[0]
    entry = float(b0["close"])
    if (open_px - entry) / open_px < GAP_MIN:
        return {"filled": False}
    stop = entry * STOP_SHORT
    target = sup + COVER_OFF if entry > sup else None
    for _, b in bar_all.iloc[1:].iterrows():
        if b["high"] >= stop:
            px = max(stop, float(b["open"]))
            return {"filled": True, "entry": entry, "exit": px, "reason": "止损",
                    "ret": (entry / px - 1) * 100}
        if target is not None and b["low"] <= target:
            px = min(target, float(b["open"]))
            return {"filled": True, "entry": entry, "exit": px, "reason": "回补",
                    "ret": (entry / px - 1) * 100}
    px = float(bar_all["close"].iloc[-1])
    return {"filled": True, "entry": entry, "exit": px, "reason": "尾盘", "ret": (entry / px - 1) * 100}


def sim_long(bar_all: pd.DataFrame, open_px: float, prev_close: float, atr: float) -> dict:
    """09:45 低开修复：第一根 15 分钟收回开盘价则按开盘价买入。"""
    b0 = bar_all.iloc[0]
    if float(b0["close"]) < open_px:
        return {"filled": False}
    entry, stop = open_px, open_px * STOP_ATR
    target = prev_close + TARGET_ATR * atr
    for _, b in bar_all.iloc[1:].iterrows():
        if b["low"] <= stop:
            px = min(stop, float(b["open"]))
            return {"filled": True, "entry": entry, "exit": px, "reason": "止损", "ret": (px / entry - 1) * 100}
        if b["high"] >= target:
            px = max(target, float(b["open"]))
            return {"filled": True, "entry": entry, "exit": px, "reason": "止盈", "ret": (px / entry - 1) * 100}
    px = float(bar_all["close"].iloc[-1])
    return {"filled": True, "entry": entry, "exit": px, "reason": "尾盘", "ret": (px / entry - 1) * 100}


def run(code: str, scale: int, side: str, cfg: dict) -> pd.DataFrame:
    d = daily(code)
    sec = idx(cfg["sector"]).rename(columns={"ret1": "sec_ret1"})
    bars = m5(code, scale)
    d = d.merge(sec, on="date", how="left")
    rows = []
    for _, r in d.iterrows():
        day = bars[bars["date"] == r["date"]]
        if len(day) < 2 or pd.isna(r["atr14"]) or pd.isna(r["prev_close"]):
            continue
        o = float(day["open"].iloc[0])
        gap = (o / float(r["prev_close"]) - 1) * 100
        if side == "short":
            if gap < cfg["short_gap_min"]:
                continue
            res = sim_short(day, o, float(r["sup"]))
            kind = "B反T"
        else:
            deep = gap <= cfg["long_deep"]
            shallow = (gap >= cfg["long_shallow"][0]) and (gap <= cfg["long_shallow"][1])
            beta = (r["sec_ret1"] or 0) >= 0.5
            if not (deep or (shallow and beta)):
                continue
            res = sim_long(day, o, float(r["prev_close"]), float(r["atr14"]))
            kind = "C低开"
        if not res.get("filled"):
            continue
        net = res["ret"] - fees.COST_BASE
        rows.append({"code": code, "date": r["date"], "rule": kind, "gap_pct": round(gap, 2),
                     "entry": round(res["entry"], 2), "exit": round(res["exit"], 2),
                     "reason": res["reason"], "ret": round(res["ret"], 2), "net": round(net, 2),
                     "win": bool(net > 0)})
    return pd.DataFrame(rows)


def stat(t: pd.DataFrame, label: str) -> dict:
    if t.empty:
        return {"window": label, "trades": 0}
    return {"window": label, "trades": int(len(t)), "wins": int(t["win"].sum()),
            "win_pct": round(float(t["win"].mean() * 100), 1),
            "mean_net": round(float(t["net"].mean()), 2),
            "sum_net": round(float(t["net"].sum()), 2),
            "worst": round(float(t["net"].min()), 2)}


def split_rounds(t: pd.DataFrame, n: int, label: str) -> list[dict]:
    """按交易日切成 n 个等长窗口，逐轮统计（看稳定性）。"""
    days = sorted(t["date"].unique()) if len(t) else []
    if len(days) < n:
        return []
    edges = np.linspace(0, len(days), n + 1).astype(int)
    out = []
    for i in range(n):
        sub = t[t["date"].isin(days[edges[i]:edges[i + 1]])]
        s = stat(sub, f"{label} 第{i+1}轮 {days[edges[i]]}~{days[edges[i+1]-1]}")
        out.append(s)
    return out



def run_short15(code: str, cfg: dict, gate: float | None) -> pd.DataFrame:
    """15 分钟窗口验证「09:45 位置门槛」：第一根 09:45、第二根 10:00，正好能同时看门槛与反T。
    gate=None 表示不设门槛；gate=-0.85 表示要求 09:45 相对开盘 > -0.85%。"""
    d = daily(code)
    bars = m5(code, 15)
    rows = []
    for _, r in d.iterrows():
        day = bars[bars["date"] == r["date"]]
        if len(day) < 4 or pd.isna(r["prev_close"]):
            continue
        o = float(day["open"].iloc[0])
        gap = (o / float(r["prev_close"]) - 1) * 100
        if gap < cfg["short_gap_min"]:
            continue
        b935, b1000 = day.iloc[0], day.iloc[1]
        pos935 = (float(b935["close"]) / o - 1) * 100
        if gate is not None and pos935 <= gate:
            continue
        if (o - float(b1000["close"])) / o < GAP_MIN:
            continue
        res = sim_short(day.iloc[1:].reset_index(drop=True), o, float(r["sup"]))
        if not res.get("filled"):
            continue
        rows.append({"code": code, "date": r["date"], "gap_pct": round(gap, 2),
                     "pos935": round(pos935, 2), "net": round(res["ret"] - fees.COST_BASE, 2),
                     "win": bool(res["ret"] - fees.COST_BASE > 0)})
    return pd.DataFrame(rows)


def sweep_stop(code: str, cfg: dict, scale: int, stops: tuple[float, ...]) -> list[dict]:
    """反T 止损单变量扫描（保持其它参数不变）。"""
    d, bars, out = daily(code), m5(code, scale), []
    for st in stops:
        rr = []
        for _, r in d.iterrows():
            day = bars[bars["date"] == r["date"]]
            if len(day) < 2 or pd.isna(r["prev_close"]):
                continue
            o = float(day["open"].iloc[0])
            if (o / float(r["prev_close"]) - 1) * 100 < cfg["short_gap_min"]:
                continue
            b0 = day.iloc[0]
            entry = float(b0["close"])
            if (o - entry) / o < GAP_MIN:
                continue
            stop = entry * (1 + st)
            tgt = float(r["sup"]) + COVER_OFF if entry > float(r["sup"]) else None
            got = None
            for _, b in day.iloc[1:].iterrows():
                if b["high"] >= stop:
                    got = (entry / max(stop, float(b["open"])) - 1) * 100
                    break
                if tgt is not None and b["low"] <= tgt:
                    got = (entry / min(tgt, float(b["open"])) - 1) * 100
                    break
            if got is None:
                got = (entry / float(day["close"].iloc[-1]) - 1) * 100
            rr.append(got - fees.COST_BASE)
        if rr:
            a = np.array(rr)
            out.append({"code": code, "scale": f"{scale}min", "stop_pct": round(st * 100, 1),
                        "trades": len(a), "win_pct": round(float((a > 0).mean() * 100), 1),
                        "mean_net": round(float(a.mean()), 2), "sum_net": round(float(a.sum()), 2),
                        "worst": round(float(a.min()), 2)})
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows, rounds, all_trades = [], [], []
    for code, cfg in STOCKS.items():
        # 30 分钟：反T（10:00 决策点精确）
        tb = run(code, 30, "short", cfg)
        tb["name"] = cfg["name"]
        all_trades.append(tb)
        rows.append(stat(tb, f"{code} {cfg['name']} 反T｜30min 全窗口"))
        rounds += split_rounds(tb, 4, f"{code} 反T(30min)")
        # 15 分钟：低开修复（09:45 近似 09:35）
        tc = run(code, 15, "long", cfg)
        tc["name"] = cfg["name"]
        all_trades.append(tc)
        rows.append(stat(tc, f"{code} {cfg['name']} 低开修复｜15min 全窗口"))
        rounds += split_rounds(tc, 2, f"{code} 低开修复(15min)")
    res = pd.DataFrame(rows)
    rnd = pd.DataFrame(rounds)
    tr = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    tr.to_csv(OUT / "trades_long_window.csv", index=False, encoding="utf-8-sig")
    res.to_csv(OUT / "window_summary.csv", index=False, encoding="utf-8-sig")
    rnd.to_csv(OUT / "rounds_summary.csv", index=False, encoding="utf-8-sig")
    (OUT / "results.json").write_text(json.dumps({
        "meta": {"source_30min": "sina 1023 根 = 128 个交易日",
                 "source_15min": "sina 1023 根 = 64 个交易日",
                 "note_15min": "第一根结束于 09:45，用于代替 09:35（差 10 分钟）",
                 "fee_pct": fees.COST_BASE, "target_atr": TARGET_ATR, "stop": "0.994×开盘价",
                 "short_gap_min": 1.2, "short_break": 0.3},
        "windows": res.to_dict(orient="records"),
        "rounds": rnd.to_dict(orient="records"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    # 09:45 位置门槛的 A/B 对照（15 分钟，64 天）
    ab = []
    for code, cfg in STOCKS.items():
        for gate, tag in ((None, "不设门槛"), (-0.85, "门槛 >-0.85%")):
            t = run_short15(code, cfg, gate)
            ab.append(stat(t, f"{code} {cfg['name']} 反T(15min) {tag}"))
    ab = pd.DataFrame(ab)
    ab.to_csv(OUT / "gate_ab.csv", index=False, encoding="utf-8-sig")
    # 止损单变量扫描（跨尺度）
    sw = []
    for code, cfg in STOCKS.items():
        for scale in (30, 15):
            sw += sweep_stop(code, cfg, scale, (0.01, 0.02, 0.025, 0.03, 0.035, 0.04, 0.05))
    sw = pd.DataFrame(sw)
    sw.to_csv(OUT / "stop_sweep.csv", index=False, encoding="utf-8-sig")
    print("\n== 反T 止损扫描 ==")
    print(sw.to_string(index=False))

    print("\n== 09:45 位置门槛 A/B（15min，64 个交易日）==")
    print(ab.to_string(index=False))

    print("== 全窗口 ==")
    print(res.to_string(index=False))
    print("\n== 分轮（稳定性）==")
    print(rnd.to_string(index=False))
    if len(tr):
        print("\n== 按缺口分档（全部成交）==")
        for code in STOCKS:
            x = tr[tr["code"] == code].copy()
            x["bin"] = pd.cut(x["gap_pct"], [-99, -5, -1.25, -0.5, 1.2, 2.5, 5, 99])
            g = x.groupby("bin", observed=True).agg(n=("net", "size"), win=("win", "mean"),
                                                    mean=("net", "mean"))
            print(f"\n{code}:")
            print(g.assign(win=(g["win"] * 100).round(1), mean=g["mean"].round(2)).to_string())


if __name__ == "__main__":
    main()
