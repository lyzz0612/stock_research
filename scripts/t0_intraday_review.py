# -*- coding: utf-8 -*-
"""近 N 日分时 T0 复盘：日型分类 + 多套 T0 规则的可执行收益对照。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\t0_intraday_review.py 603799 --end 2026-12-21 --days 5
  .venv\\Scripts\\python.exe scripts\\t0_intraday_review.py 603799 --end 2026-12-21 --sample-days 21 --out-dir experiments\\xxx

口径:
- 日线只取 <= 当日的前一交易日，用来生成盘前关键位（复用 tech_levels.snapshot，无未来函数）。
- 分时用新浪 5 分钟线（约最近 1023 根，可覆盖 ~21 个交易日）；1 分钟线仅作补充核对。
- 支撑簇 = {前一日最低, 枢轴 S1, 20 日波段 23.6% 回撤} 的 [最小, 最大] 区间；
  阻力簇 = {前一日最高, 枢轴 R1} 的 [最小, 最大] 区间。买/卖都挂在簇的内侧边缘。
- 四套规则（每套都带止损与 14:55 时间平仓，限价单按“价格触及即成交”的理想假设）:
  A 区间正T：支撑簇上沿买 -> 阻力簇下沿卖
  B 高开反T：跳空高开 >= +0.5% 时开盘卖出 -> 回补到支撑簇上沿/14:55
  C 低开修复正T：跳空低开 <= -0.5% 且 30 分钟内 5 分钟收盘收回开盘价 -> 开盘价买 -> 昨收 + 0.5ATR
  D VWAP 偏离正T：价格低于 VWAP 0.6% 买 -> 回到 VWAP +0.6% 卖
- 收益 = 卖价/买价 - 1（正T）或 卖价/回补价 - 1（反T），未计佣金、印花税、过户费、滑点。
- “日型分流”= 开盘按缺口决定 B / C，其余走 A；不做 D（作为对照规则保留）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys

import numpy as np
import pandas as pd
import requests

import _common as common
import tech_levels

UA = {"User-Agent": "Mozilla/5.0"}
SINA_KLINE = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
TICK = 0.01
STOP_ATR = 0.35          # 止损 = 入场价 - 0.35 * ATR14
VWAP_K = 0.006           # VWAP 偏离阈值 0.6%
GAP_UP = 0.005           # 高开阈值 +0.5%
GAP_DOWN = -0.005        # 低开阈值 -0.5%
TARGET_ATR = 0.5         # 低开修复目标 = 昨收 + 0.5 * ATR
ROUND_STEP = 0.5         # 整数关口步长（元）
A_MIN_SPACE_ATR = 0.0    # 区间正T 最小目标空间（ATR 倍数），0 = 不限制；>0 时目标顺延到下一档阻力
B_CONFIRM_BARS = 1       # 高开反T 跌破开盘价的确认根数（5 分钟）
B_STOP_PCT = 0.01        # 高开反T 止损 = 卖出价 × (1 + 该比例)


# ---------------------------------------------------------------- 数据

def fetch_intraday(sym: str, scale: int, datalen: int = 1023) -> pd.DataFrame:
    r = requests.get(SINA_KLINE, params={"symbol": sym, "scale": scale, "ma": "no", "datalen": datalen},
                     headers=UA, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError(f"新浪 {scale} 分钟线返回异常: {str(data)[:120]}")
    df = pd.DataFrame(data)
    df["time"] = pd.to_datetime(df["day"])
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[["time", "open", "high", "low", "close", "volume"]].dropna().sort_values("time")
    df["date"] = df["time"].dt.strftime("%Y-%m-%d")
    df["hm"] = df["time"].dt.strftime("%H:%M")
    return df.reset_index(drop=True)


def with_vwap(day: pd.DataFrame) -> pd.DataFrame:
    d = day.copy()
    typical = (d["high"] + d["low"] + d["close"]) / 3
    amt = (typical * d["volume"]).cumsum()
    vol = d["volume"].cumsum().replace(0, np.nan)
    d["vwap"] = amt / vol
    return d


# ---------------------------------------------------------------- 单日指标

def day_features(d: pd.DataFrame) -> dict:
    d = with_vwap(d)
    o, c = float(d["open"].iloc[0]), float(d["close"].iloc[-1])
    h, l = float(d["high"].max()), float(d["low"].min())
    hi_hm = d.loc[d["high"].idxmax(), "hm"]
    lo_hm = d.loc[d["low"].idxmin(), "hm"]
    first30 = d[d["hm"] <= "10:00"]
    feats = {
        "open": round(o, 2), "high": round(h, 2), "low": round(l, 2), "close": round(c, 2),
        "high_time": hi_hm, "low_time": lo_hm,
        "vwap": round(float(d["vwap"].iloc[-1]), 3),
        "amplitude_pct": None, "gap_pct": None, "close_vs_open_pct": round((c / o - 1) * 100, 2),
    }
    if len(first30):
        feats.update({
            "h30": round(float(first30["high"].max()), 2),
            "l30": round(float(first30["low"].min()), 2),
            "c30": round(float(first30["close"].iloc[-1]), 2),
            "vwap30": round(float(first30["vwap"].iloc[-1]), 3),
        })
    return feats


def day_type(row: dict) -> str:
    """事后日型（仅用于分组统计；规则选择只依赖开盘缺口与早盘确认）。"""
    gap, amp = row["gap_pct"], row["amplitude_pct"]
    up = row["close_vs_open_pct"] > 0
    if gap is not None and gap >= GAP_UP * 100:
        return "高开续涨" if up else "高开回落"
    if gap is not None and gap <= GAP_DOWN * 100:
        return "低开修复" if up else "低开续跌"
    if amp is not None and amp < 1.5:
        return "窄幅震荡"
    return "平开宽幅"


# ---------------------------------------------------------------- 策略模拟

def _exit_at_close(d: pd.DataFrame, reason: str) -> dict:
    return {"price": round(float(d["close"].iloc[-1]), 2), "time": d["hm"].iloc[-1], "reason": reason}


def sim_long_limit(d: pd.DataFrame, buy_px: float, sell_px: float, stop_atr: float) -> dict:
    """正T：限价买 -> 限价卖 / 止损 / 尾盘平。开盘已低于限价则按开盘价成交（更优价）。"""
    out = {"filled": False, "entry": None, "ret_pct": 0.0, "entry_time": None, "exit": None}
    for i in range(len(d)):
        row = d.iloc[i]
        if not out["filled"]:
            if row["low"] <= buy_px:
                out["filled"] = True
                out["entry"] = round(min(buy_px, float(row["open"])), 2)
                out["entry_time"] = row["hm"]
                out["stop"] = round(out["entry"] - STOP_ATR * stop_atr, 2)
                out["sell_px"] = round(max(sell_px, out["entry"] * 1.004), 2)
            continue
        if row["low"] <= out["stop"]:
            out["exit"] = {"price": out["stop"], "time": row["hm"], "reason": "止损"}
            break
        if row["high"] >= out["sell_px"]:
            out["exit"] = {"price": round(max(out["sell_px"], float(row["open"])), 2),
                           "time": row["hm"], "reason": "目标"}
            break
    if out["filled"] and out["exit"] is None:
        out["exit"] = _exit_at_close(d, "尾盘平")
    if out["filled"]:
        out["ret_pct"] = round((out["exit"]["price"] / out["entry"] - 1) * 100, 2)
    return out


def sim_short_break(d: pd.DataFrame, open_px: float, cover_px: float, stop_pct: float = 0.01,
                    confirm_bars: int = 1) -> dict:
    """高开反T（右侧确认）：高开后连续 confirm_bars 根 5 分钟收盘跌破开盘价才卖出 -> 回补 / 止损 / 尾盘回补。"""
    out = {"filled": False, "entry": None, "ret_pct": 0.0, "entry_time": None, "exit": None,
           "cover_px": cover_px}
    below = 0
    for i in range(1, len(d)):
        row = d.iloc[i]
        if not out["filled"]:
            below = below + 1 if row["close"] < open_px else 0
            if below >= confirm_bars:
                out["filled"] = True
                out["entry"] = round(float(row["close"]), 2)
                out["entry_time"] = row["hm"]
                out["stop"] = round(out["entry"] * (1 + stop_pct), 2)
            continue
        if row["high"] >= out["stop"]:
            out["exit"] = {"price": round(max(out["stop"], float(row["open"])), 2),
                           "time": row["hm"], "reason": "止损"}
            break
        if row["low"] <= cover_px:
            out["exit"] = {"price": round(min(cover_px, float(row["open"])), 2),
                           "time": row["hm"], "reason": "回补"}
            break
    if not out["filled"]:
        return out
    if out["exit"] is None:
        out["exit"] = _exit_at_close(d, "尾盘回补")
    out["ret_pct"] = round((out["entry"] / out["exit"]["price"] - 1) * 100, 2)
    return out


def sim_vwap_revert(d: pd.DataFrame, k: float = VWAP_K, stop_atr: float | None = None) -> dict:
    """VWAP 偏离正T：跌破 VWAP*(1-k) 买，回到 VWAP*(1+k) 卖，止损 0.35ATR，尾盘平。"""
    atr = stop_atr if stop_atr else 0.0
    d = with_vwap(d)
    out = {"filled": False, "entry": None, "ret_pct": 0.0, "entry_time": None, "exit": None}
    target = None
    for i in range(1, len(d)):
        row = d.iloc[i]
        prev_vwap = float(d["vwap"].iloc[i - 1])
        if not out["filled"]:
            buy_px = round(prev_vwap * (1 - k), 2)
            if row["low"] <= buy_px:
                out["filled"] = True
                out["entry"] = buy_px
                out["entry_time"] = row["hm"]
                out["entry_vwap"] = round(prev_vwap, 3)
                target = round(prev_vwap * (1 + k), 2)
                stop = round(buy_px - STOP_ATR * atr, 2) if atr else None
            continue
        if stop and row["low"] <= stop:
            out["exit"] = {"price": stop, "time": row["hm"], "reason": "止损"}
            break
        if row["high"] >= target:
            out["exit"] = {"price": target, "time": row["hm"], "reason": "目标"}
            break
    if out["filled"] and out["exit"] is None:
        out["exit"] = _exit_at_close(d, "尾盘平")
    if out["filled"]:
        out["ret_pct"] = round((out["exit"]["price"] / out["entry"] - 1) * 100, 2)
    return out


def sim_gap_recovery(d: pd.DataFrame, target: float, stop: float) -> dict:
    """低开修复正T：30 分钟内 5 分钟收盘收回开盘价 -> 开盘价买入，目标 昨收+0.5ATR。"""
    open_px = float(d["open"].iloc[0])
    out = {"filled": False, "entry": round(open_px, 2), "ret_pct": 0.0, "entry_time": None,
           "exit": None, "target": target, "stop": stop}
    for i in range(len(d)):
        row = d.iloc[i]
        if not out["filled"]:
            if row["hm"] >= "09:35" and row["close"] >= open_px:
                out["filled"] = True
                out["entry_time"] = row["hm"]
            continue
        if row["low"] <= stop:
            out["exit"] = {"price": stop, "time": row["hm"], "reason": "止损"}
            break
        if row["high"] >= target:
            out["exit"] = {"price": target, "time": row["hm"], "reason": "目标"}
            break
    if out["filled"] and out["exit"] is None:
        out["exit"] = _exit_at_close(d, "尾盘平")
    if out["filled"]:
        out["ret_pct"] = round((out["exit"]["price"] / out["entry"] - 1) * 100, 2)
    return out


# ---------------------------------------------------------------- 主流程

def review(code: str, end: str, sample_days: int, focus_n: int,
           m5_csv: str | None = None, refresh: bool = False) -> dict:
    sym = common.normalize_symbol(code)
    daily_end = tech_levels.snapshot(code, end, refresh=refresh)["date"]  # 校验日线可用并取截止日
    daily_dates = sorted(set(pd.read_csv(covering_daily_path(sym, daily_end))["date"].astype(str).str[:10]))

    if m5_csv:
        m5 = pd.read_csv(m5_csv)
        m5["time"] = pd.to_datetime(m5["time"])
        m5["date"] = m5["time"].dt.strftime("%Y-%m-%d")
        m5["hm"] = m5["time"].dt.strftime("%H:%M")
    else:
        m5 = fetch_intraday(sym, 5)

    counts = m5.groupby("date").size()
    full_days = sorted(counts[counts >= 40].index)[-sample_days:]
    focus_days = full_days[-focus_n:]

    records = []
    for day in full_days:
        prev = [x for x in daily_dates if x < day][-1]
        snap = tech_levels.snapshot(code, prev, refresh=False)
        d = m5[m5["date"] == day].reset_index(drop=True)
        feat = day_features(d)

        prev_close = snap["close"]
        atr = snap["atr14"]
        pivot = snap["pivot"]
        fib_236 = ((snap.get("fib_20d") or {}).get("levels") or {}).get("23.6%")
        # 整数关口（0.5 元一档）：价格 30~35 区间最常见的挂单/止盈位
        rnd_up = (int(prev_close / ROUND_STEP) + 1) * ROUND_STEP
        rnd_down = int(prev_close / ROUND_STEP) * ROUND_STEP
        sup_pool = [v for v in (snap["low"], pivot["S1"], fib_236, rnd_down) if v]
        res_pool = [v for v in (snap["high"], pivot["R1"], rnd_up, rnd_up + ROUND_STEP) if v]
        below = [v for v in sup_pool if v <= prev_close * 1.0005]
        above = [v for v in res_pool if v >= prev_close * 0.9995]
        sup_px = max(below) if below else min(sup_pool)          # 最近的下方支撑
        res_px = min(above) if above else max(res_pool)          # 最近的上方阻力
        buy_px = round(sup_px - 0.03, 2)
        sell_px = round(res_px - 0.03, 2)
        # 目标空间不足时顺延到下一档阻力（避免“目标打不到、尾盘平”）
        if A_MIN_SPACE_ATR > 0:
            wide = sorted(v for v in res_pool if v - buy_px >= A_MIN_SPACE_ATR * atr)
            if wide:
                res_px = wide[0]
                sell_px = round(res_px - 0.03, 2)

        feat["gap_pct"] = round((feat["open"] / prev_close - 1) * 100, 2)
        feat["amplitude_pct"] = round((feat["high"] - feat["low"]) / prev_close * 100, 2)
        feat["date"] = day
        feat["prev_date"] = prev
        feat["prev_close"] = prev_close
        feat["day_type"] = day_type(feat)

        # 策略 A 区间正T
        a = sim_long_limit(d, buy_px, sell_px, atr)
        a.update({"buy_px": buy_px, "sell_px": sell_px, "sup_px": round(sup_px, 2),
                  "res_px": round(res_px, 2)})
        # 策略 B 高开反T（跌破开盘价确认后卖）
        if feat["gap_pct"] >= GAP_UP * 100:
            b = sim_short_break(d, feat["open"], round(sup_px + 0.02, 2), stop_pct=B_STOP_PCT,
                               confirm_bars=B_CONFIRM_BARS)
        else:
            b = {"filled": False, "reason": "未高开", "ret_pct": 0.0}
        # 策略 C 低开修复正T
        if feat["gap_pct"] <= GAP_DOWN * 100:
            target = round(prev_close + TARGET_ATR * atr, 2)
            stop = round((feat.get("l30") or feat["low"]) - 0.05, 2)
            c = sim_gap_recovery(d, target, stop)
        else:
            c = {"filled": False, "reason": "未低开", "ret_pct": 0.0}
        # 策略 D VWAP 偏离
        dv = sim_vwap_revert(d, VWAP_K, atr)

        records.append({
            "date": day, "prev_date": prev,
            "pre_open": {
                "prev_close": prev_close, "atr14": atr, "pivot": pivot,
                "support_px": round(sup_px, 2), "resistance_px": round(res_px, 2),
                "ma": snap["ma"], "rsi14": snap["rsi14"], "kdj": snap["kdj"],
                "macd_hist": snap["macd"]["hist"], "volume_vs_ma20": snap["volume_vs_ma20"],
                "atr_range": snap["atr_range"], "signals": snap["signals"],
            },
            "intraday": feat,
            "strategies": {"A_区间正T": a, "B_高开反T": b, "C_低开修复": c, "D_VWAP偏离": dv},
        })

    # 最优理论 T0（按 5 分钟收盘价，事后上界）
    for rec in records:
        d = m5[m5["date"] == rec["date"]].reset_index(drop=True)
        rec["best"] = best_t0(d)

    # 日型分流：高开->B，低开->C，其余->A
    for rec in records:
        gap = rec["intraday"]["gap_pct"]
        rec["routed"] = "B_高开反T" if gap >= GAP_UP * 100 else (
            "C_低开修复" if gap <= GAP_DOWN * 100 else "A_区间正T")
        rec["routed_ret_pct"] = rec["strategies"][rec["routed"]]["ret_pct"]

    return {"code": sym, "end": daily_end, "sample_days": len(records),
            "focus_days": focus_days, "records": records}


def covering_daily_path(sym: str, end: str):
    """找一份截止日 >= end 的日线缓存（同 symbol，取覆盖终点最大的一份）。"""
    best = None
    for path in common.DATA_DIR.glob(f"a_{sym}_daily_qfq_*.csv"):
        m = re.search(r"_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.csv$", path.name)
        if not m or m.group(2) < end:
            continue
        if best is None or m.group(2) > best[0]:
            best = (m.group(2), path)
    if best is None:
        raise FileNotFoundError(f"缺少 {sym} 日线缓存（截止 >= {end}），请先运行 scripts/fetch.py daily {sym} --end {end}")
    return best[1]


def best_t0(d: pd.DataFrame) -> dict:
    """事后最优正T/反T（按 5 分钟收盘价）。"""
    close = d["close"].to_numpy()
    hm = d["hm"].tolist()
    n = len(close)
    best_long = {"ret_pct": 0.0}
    best_short = {"ret_pct": 0.0}
    # 正T：买在 i，卖在之后 j
    for i in range(n - 1):
        j = int(np.argmax(close[i + 1:])) + i + 1
        r = (close[j] / close[i] - 1) * 100
        if r > best_long["ret_pct"]:
            best_long = {"ret_pct": round(float(r), 2), "buy": float(close[i]), "buy_time": hm[i],
                         "sell": float(close[j]), "sell_time": hm[j]}
    for i in range(n - 1):
        j = int(np.argmin(close[i + 1:])) + i + 1
        r = (close[i] / close[j] - 1) * 100
        if r > best_short["ret_pct"]:
            best_short = {"ret_pct": round(float(r), 2), "sell": float(close[i]), "sell_time": hm[i],
                          "buy": float(close[j]), "buy_time": hm[j]}
    return {"long": best_long, "short": best_short}


def range_stats(records: list[dict]) -> dict:
    """盘前区间覆盖率、缺口与极值时点分布（用于检验盘前方法本身）。"""
    n = len(records)
    cov = {"within_0.5atr": 0, "within_1atr": 0, "within_s1r1": 0, "within_s2r2": 0}
    low_early = high_early = high_late = 0
    gap_up = gap_down = 0
    gap_up_down = gap_down_up = 0
    amps, atrs = [], []
    for r in records:
        i, p = r["intraday"], r["pre_open"]
        ar, pv = p["atr_range"], p["pivot"]
        if ar["close_minus_0.5atr"] <= i["low"] and i["high"] <= ar["close_plus_0.5atr"]:
            cov["within_0.5atr"] += 1
        if ar["close_minus_atr"] <= i["low"] and i["high"] <= ar["close_plus_atr"]:
            cov["within_1atr"] += 1
        if pv["S1"] <= i["low"] and i["high"] <= pv["R1"]:
            cov["within_s1r1"] += 1
        if pv["S2"] <= i["low"] and i["high"] <= pv["R2"]:
            cov["within_s2r2"] += 1
        low_early += i["low_time"] <= "10:00"
        high_early += i["high_time"] <= "10:00"
        high_late += i["high_time"] >= "13:00"
        amps.append(i["amplitude_pct"])
        atrs.append(round(p["atr14"] / i["prev_close"] * 100, 2))
        if i["gap_pct"] >= GAP_UP * 100:
            gap_up += 1
            gap_up_down += i["close_vs_open_pct"] < 0
        elif i["gap_pct"] <= GAP_DOWN * 100:
            gap_down += 1
            gap_down_up += i["close_vs_open_pct"] > 0
    return {
        "days": n,
        "coverage": {k: {"days": v, "pct": round(v / n * 100, 1)} for k, v in cov.items()},
        "amplitude_mean_pct": round(float(np.mean(amps)), 2),
        "atr_mean_pct": round(float(np.mean(atrs)), 2),
        "low_before_1000": low_early, "high_before_1000": high_early, "high_after_1300": high_late,
        "gap_up_days": gap_up, "gap_up_close_below_open": gap_up_down,
        "gap_down_days": gap_down, "gap_down_close_above_open": gap_down_up,
    }


def summarize(records: list[dict], focus: list[dict]) -> dict:
    names = ["A_区间正T", "B_高开反T", "C_低开修复", "D_VWAP偏离"]

    def filled(rec: dict, name: str) -> bool:
        key = rec["routed"] if name == "routed" else name
        return bool(rec["strategies"][key].get("filled"))

    def ret(rec: dict, name: str) -> float:
        return rec["routed_ret_pct"] if name == "routed" else rec["strategies"][name]["ret_pct"]

    def stats(rs, name):
        vals = [ret(r, name) for r in rs if filled(r, name)]
        days = [ret(r, name) for r in rs]
        if not days:
            return None
        win = sum(v > 0 for v in vals)
        return {"days": len(days), "trades": len(vals),
                "win_rate_pct": round(win / len(vals) * 100, 1) if vals else None,
                "mean_trade_pct": round(float(np.mean(vals)), 2) if vals else None,
                "sum_pct": round(float(np.sum(days)), 2),
                "worst_pct": round(float(min(days)), 2), "best_pct": round(float(max(days)), 2)}

    out = {"sample": {}, "focus": {}}
    for label, rs in (("sample", records), ("focus", focus)):
        out[label] = {
            "trades": {name: stats(rs, name) for name in names},
            "routed": stats(rs, "routed"),
        }
    by_type = {}
    for name in names + ["routed"]:
        grp = {}
        for r in records:
            grp.setdefault(r["intraday"]["day_type"], []).append((ret(r, name), filled(r, name)))
        by_type[name] = {}
        for t, pairs in grp.items():
            vals = [v for v, f in pairs if f]
            by_type[name][t] = {"days": len(pairs), "trades": len(vals),
                                "mean_trade_pct": round(float(np.mean(vals)), 2) if vals else None,
                                "sum_pct": round(float(sum(v for v, _ in pairs)), 2),
                                "positive": int(sum(v > 0 for v in vals))}
    out["by_day_type"] = by_type
    out["range_stats"] = {"sample": range_stats(records), "focus": range_stats(focus)}
    return out


def main(argv=None) -> None:
    common.init_console()
    p = argparse.ArgumentParser(description="近 N 日分时 T0 复盘（日型 + 多规则收益对照）",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("code")
    p.add_argument("--end", default="", help="截止交易日，默认今天")
    p.add_argument("--sample-days", type=int, default=21, help="扩展样本交易日数，默认 21")
    p.add_argument("--days", type=int, default=5, help="重点窗口交易日数，默认 5")
    p.add_argument("--m5-csv", default="", help="离线 5 分钟 CSV（time,open,high,low,close,volume）")
    p.add_argument("--json", action="store_true", help="打印完整 JSON")
    p.add_argument("--out-dir", default="", help="写出 results.json / per_day.csv")
    p.add_argument("--refresh", action="store_true")
    args = p.parse_args(argv)

    end = common.norm_date(args.end) if args.end else common.today()
    res = review(args.code, end, args.sample_days, args.days, args.m5_csv or None, args.refresh)
    res["summary"] = summarize(res["records"], [r for r in res["records"] if r["date"] in res["focus_days"]])
    res["params"] = {"stop_atr": STOP_ATR, "vwap_k": VWAP_K, "gap_up": GAP_UP, "gap_down": GAP_DOWN,
                     "target_atr": TARGET_ATR, "round_step": ROUND_STEP, "tick": TICK}

    rows = []
    for r in res["records"]:
        i = r["intraday"]
        rows.append({
            "date": r["date"], "prev_close": i["prev_close"], "open": i["open"], "high": i["high"],
            "low": i["low"], "close": i["close"], "gap_pct": i["gap_pct"], "amplitude_pct": i["amplitude_pct"],
            "low_time": i["low_time"], "high_time": i["high_time"], "day_type": i["day_type"],
            "A区间正T": r["strategies"]["A_区间正T"]["ret_pct"],
            "A成交": r["strategies"]["A_区间正T"]["filled"],
            "B高开反T": r["strategies"]["B_高开反T"]["ret_pct"],
            "C低开修复": r["strategies"]["C_低开修复"]["ret_pct"],
            "D_VWAP": r["strategies"]["D_VWAP偏离"]["ret_pct"],
            "routed": r["routed"], "routed_ret": r["routed_ret_pct"],
            "best_long": r["best"]["long"]["ret_pct"], "best_short": r["best"]["short"]["ret_pct"],
        })
    table = pd.DataFrame(rows)
    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", None)
    print(f"=== {res['code']} 分时 T0 复盘：样本 {res['sample_days']} 日，重点窗口 {res['focus_days'][0]}~{res['focus_days'][-1]} ===")
    print(table.tail(res["sample_days"]).to_string(index=False))
    print("\n--- 逐套规则（全样本 / 重点窗口）---")
    for label in ("sample", "focus"):
        print(label, json.dumps(res["summary"][label]["trades"], ensure_ascii=False))
        print(label, "routed", json.dumps(res["summary"][label]["routed"], ensure_ascii=False))
    print("\n--- 按日型分组（全样本，平均收益 %）---")
    for name, grp in res["summary"]["by_day_type"].items():
        print(name, json.dumps(grp, ensure_ascii=False))

    if args.out_dir:
        from pathlib import Path
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        table.to_csv(out / "per_day.csv", index=False, encoding="utf-8")
        focus_tbl = table[table["date"].isin(res["focus_days"])]
        focus_tbl.to_csv(out / "focus_days.csv", index=False, encoding="utf-8")
        (out / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str) + "\n",
                                          encoding="utf-8")
        print(f"\n已写出: {out}/results.json, per_day.csv, focus_days.csv")

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
