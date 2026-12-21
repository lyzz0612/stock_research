# -*- coding: utf-8 -*-
"""开盘前技术面快照：基于截至指定日期的日线，计算常用技术指标与关键价位。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\tech_levels.py 603799 --date 2026-12-18
  .venv\\Scripts\\python.exe scripts\\tech_levels.py 603799 --date 2026-12-18 --json

说明:
- 只使用 date 及之前的日线（默认前复权），不会读到 date 之后的行情，适合盘前复盘/预案。
- 自动复用 data/ 日线缓存；缺失时调用 akshare 腾讯日线并落盘。
- 输出：均线、MACD、RSI、KDJ、BOLL、ATR、量比、枢轴点、20 日波段斐波那契回撤、
  近期高低点、ATR 波动区间，以及一句结构化信号摘要。
- 盘前使用时请把 --date 指定为上一交易日（或最近一个已收盘交易日）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import numpy as np
import pandas as pd

import _common as common


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values("date").reset_index(drop=True).copy()
    close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]
    for n in (5, 10, 20, 30, 60, 120):
        df[f"ma{n}"] = close.rolling(n).mean()
    df["dif"] = _ema(close, 12) - _ema(close, 26)
    df["dea"] = df["dif"].ewm(span=9, adjust=False).mean()
    df["macd"] = (df["dif"] - df["dea"]) * 2
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi14"] = 100 - 100 / (1 + avg_gain / avg_loss)
    low9, high9 = low.rolling(9).min(), high.rolling(9).max()
    rsv = (close - low9) / (high9 - low9) * 100
    df["k"] = rsv.ewm(com=2, adjust=False).mean()
    df["d"] = df["k"].ewm(com=2, adjust=False).mean()
    df["j"] = 3 * df["k"] - 2 * df["d"]
    df["bb_mid"] = close.rolling(20).mean()
    std20 = close.rolling(20).std(ddof=0)
    df["bb_up"] = df["bb_mid"] + 2 * std20
    df["bb_low"] = df["bb_mid"] - 2 * std20
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
                   axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["vol_ma5"] = vol.rolling(5).mean()
    df["vol_ma20"] = vol.rolling(20).mean()
    df["pct"] = close.pct_change() * 100
    return df


def _num(value, ndigits: int = 4):
    if value is None or (isinstance(value, float) and (np.isnan(value) or np.isinf(value))):
        return None
    return round(float(value), ndigits)


def build_snapshot(df: pd.DataFrame, symbol: str, date: str) -> dict:
    last = df.iloc[-1]
    close = float(last["close"])
    atr = float(last["atr14"]) if pd.notna(last["atr14"]) else None
    high, low = float(last["high"]), float(last["low"])
    p = (high + low + close) / 3
    pivot = {"P": p, "R1": 2 * p - low, "R2": p + (high - low),
             "S1": 2 * p - high, "S2": p - (high - low)}

    recent = {}
    for n in (5, 10, 20, 60):
        seg = df.tail(n)
        if seg.empty:
            continue
        ih, il = seg["high"].idxmax(), seg["low"].idxmin()
        recent[f"{n}d"] = {
            "high": _num(seg.at[ih, "high"], 2), "high_date": str(seg.at[ih, "date"]),
            "low": _num(seg.at[il, "low"], 2), "low_date": str(seg.at[il, "date"]),
        }

    fib = {}
    range_high = range_low = None
    seg20 = df.tail(20)
    if len(seg20) >= 5:
        range_high = float(seg20["high"].max())
        range_low = float(seg20["low"].min())
        span = range_high - range_low
        fib = {"high": _num(range_high, 2), "low": _num(range_low, 2),
               "levels": {f"{r * 100:.1f}%": _num(range_high - span * r, 2)
                          for r in (0.236, 0.382, 0.5, 0.618, 0.786)}}

    def ma(name):
        v = last.get(name)
        return _num(v, 2) if pd.notna(v) else None

    vol_ratio = None
    if pd.notna(last.get("vol_ma20")) and last["vol_ma20"] > 0:
        vol_ratio = float(last["volume"] / last["vol_ma20"])

    signals = []
    if pd.notna(last.get("ma5")) and pd.notna(last.get("ma10")):
        if close < last["ma5"] and close < last["ma10"]:
            signals.append("收盘低于 MA5/MA10，短期偏弱")
        elif close > last["ma5"] and close > last["ma10"]:
            signals.append("收盘高于 MA5/MA10，短期偏强")
        else:
            signals.append("收盘位于 MA5/MA10 之间，短期方向不明")
    if pd.notna(last.get("ma20")):
        signals.append("收盘高于 MA20" if close > last["ma20"] else "收盘低于 MA20")
    if pd.notna(last.get("ma60")):
        signals.append("收盘高于 MA60" if close > last["ma60"] else "收盘低于 MA60（中期偏弱）")
    if pd.notna(last.get("macd")):
        trend = "MACD 多头" if last["dif"] > last["dea"] else "MACD 空头"
        if len(df) >= 2 and pd.notna(df.iloc[-2]["macd"]):
            delta = last["macd"] - df.iloc[-2]["macd"]
            trend += "，柱体放大" if delta > 0 else "，柱体收缩" if delta < 0 else "，柱体持平"
        signals.append(trend)
    if pd.notna(last.get("rsi14")):
        rsi = float(last["rsi14"])
        zone = "超买" if rsi >= 70 else "超卖" if rsi <= 30 else "中性"
        signals.append(f"RSI14 {rsi:.1f}（{zone}）")
    if pd.notna(last.get("k")) and pd.notna(last.get("d")):
        signals.append("KDJ K>D（短线偏强）" if last["k"] > last["d"] else "KDJ K<D（短线偏弱）")
    if vol_ratio is not None:
        signals.append(f"成交量/20日均量 {vol_ratio:.2f} 倍")
    if atr is not None:
        signals.append(f"ATR14 {atr:.2f}（约 {atr / close * 100:.1f}% 收盘价）")

    return {
        "symbol": symbol,
        "date": date,
        "close": _num(close, 2),
        "pct_chg": _num(last.get("pct"), 2),
        "open": _num(last.get("open"), 2),
        "high": _num(high, 2),
        "low": _num(low, 2),
        "amount_yuan": _num(last.get("amount"), 2),
        "volume": _num(last.get("volume"), 2),
        "volume_vs_ma20": _num(vol_ratio, 3),
        "ma": {f"ma{n}": ma(f"ma{n}") for n in (5, 10, 20, 30, 60, 120)},
        "macd": {"dif": _num(last.get("dif")), "dea": _num(last.get("dea")),
                 "hist": _num(last.get("macd"))},
        "rsi14": _num(last.get("rsi14"), 2),
        "kdj": {"k": _num(last.get("k"), 2), "d": _num(last.get("d"), 2),
                "j": _num(last.get("j"), 2)},
        "boll": {"low": _num(last.get("bb_low"), 2), "mid": _num(last.get("bb_mid"), 2),
                 "up": _num(last.get("bb_up"), 2)},
        "atr14": _num(atr, 3),
        "pivot": {k: _num(v, 3) for k, v in pivot.items()},
        "fib_20d": fib,
        "recent_high_low": recent,
        "atr_range": {
            "close_minus_0.5atr": _num(close - 0.5 * atr, 2) if atr else None,
            "close_plus_0.5atr": _num(close + 0.5 * atr, 2) if atr else None,
            "close_minus_atr": _num(close - atr, 2) if atr else None,
            "close_plus_atr": _num(close + atr, 2) if atr else None,
        },
        "signals": signals,
    }


def snapshot(code: str, date: str, lookback_days: int = 400, refresh: bool = False) -> dict:
    sym = common.normalize_symbol(code)
    end = common.norm_date(date)
    start = (dt.date.fromisoformat(end) - dt.timedelta(days=lookback_days)).isoformat()

    def fetch():
        import akshare as ak
        return ak.stock_zh_a_hist_tx(symbol=sym, start_date=start.replace("-", ""),
                                     end_date=end.replace("-", ""), adjust="qfq")

    df, origin = common.load_cached_or_fetch(
        "a", sym, "daily", "qfq", start, end, fetch,
        "akshare.stock_zh_a_hist_tx", refresh=refresh)
    df = df.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df[df["date"] <= end]
    for c in ("open", "high", "low", "close", "volume", "amount"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if len(df) < 20:
        raise ValueError(f"截至 {end} 的日线不足 20 根（{len(df)} 根），无法计算技术指标")
    df = add_indicators(df)
    snap = build_snapshot(df, sym, end)
    snap["data_origin"] = origin
    snap["bars"] = int(len(df))
    return snap


def _fmt(v, pattern="{:.2f}"):
    return "N/A" if v is None else pattern.format(v)


def print_text(snap: dict) -> None:
    print(f"=== {snap['symbol']} 技术面快照（数据截至 {snap['date']}，共 {snap['bars']} 根日线）===")
    print(f"收盘 {_fmt(snap['close'])}（{_fmt(snap['pct_chg'], '{:+.2f}')}%）  开 {_fmt(snap['open'])}"
          f"  高 {_fmt(snap['high'])}  低 {_fmt(snap['low'])}  成交额 {_fmt(snap['amount_yuan'] / 1e8 if snap['amount_yuan'] else None)} 亿")
    ma = snap["ma"]
    print("均线: " + "  ".join(f"{k.upper()} {_fmt(v)}" for k, v in ma.items() if v is not None))
    m = snap["macd"]
    print(f"动量: DIF {_fmt(m['dif'], '{:.3f}')}  DEA {_fmt(m['dea'], '{:.3f}')}  MACD柱 {_fmt(m['hist'], '{:.3f}')}"
          f"  RSI14 {_fmt(snap['rsi14'], '{:.1f}')}")
    k = snap["kdj"]
    b = snap["boll"]
    print(f"KDJ: K {_fmt(k['k'], '{:.1f}')}  D {_fmt(k['d'], '{:.1f}')}  J {_fmt(k['j'], '{:.1f}')}"
          f"   BOLL: 下 {_fmt(b['low'])}  中 {_fmt(b['mid'])}  上 {_fmt(b['up'])}  ATR14 {_fmt(snap['atr14'], '{:.3f}')}")
    p = snap["pivot"]
    print("枢轴: " + "  ".join(f"{key} {_fmt(val)}" for key, val in p.items()))
    fib = snap.get("fib_20d") or {}
    if fib:
        print(f"20日波段 {fib['low']}~{fib['high']} 回撤: "
              + "  ".join(f"{key} {val:.2f}" for key, val in fib["levels"].items()))
    print("近期高低: " + "  ".join(
        f"{key} {v['low']:.2f}~{v['high']:.2f}" for key, v in snap["recent_high_low"].items()))
    ar = snap["atr_range"]
    print(f"ATR区间: 收盘±0.5ATR {ar['close_minus_0.5atr']}~{ar['close_plus_0.5atr']}"
          f"  收盘±ATR {ar['close_minus_atr']}~{ar['close_plus_atr']}")
    print("信号: " + "；".join(snap["signals"]))
    print(f"数据来源: {snap.get('data_origin', '')}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="开盘前技术面快照（使用项目 .venv）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("code", help="A 股代码，如 603799")
    parser.add_argument("--date", default="", help="截止交易日 YYYY-MM-DD；盘前请传上一交易日，默认今天")
    parser.add_argument("--lookback-days", type=int, default=400, help="日线回溯自然日，默认 400")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存重新拉取日线")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def main(argv=None) -> None:
    common.init_console()
    args = _build_parser().parse_args(argv)
    try:
        date = common.norm_date(args.date) if args.date else common.today()
        snap = snapshot(args.code, date, lookback_days=args.lookback_days, refresh=args.refresh)
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    if args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
    else:
        print_text(snap)


if __name__ == "__main__":
    main()
