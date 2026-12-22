# -*- coding: utf-8 -*-
"""中长线策略回测：多因子截面选股 + 月度/季度调仓。

口径（详见 ../spec.md）：
  - t 期因子只用 ≤ t 日数据；t+1 开盘成交，避免未来函数
  - 持仓 Top N 等权；双边费用 0.112%（scripts/fees.py COST_BASE），按实际换手计
  - 基准：① 池内等权 ② 沪深300

用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-22_midlong-momentum/scripts/backtest.py
  .venv/bin/python ... --freq M --top 20 --stop-ma120
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
POOL = ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"
DATA = ROOT / "data"
OUT = ROOT / "experiments/2026-12-22_midlong-momentum"
FEE = 0.00112  # 双边往返，与 scripts/fees.py 的 COST_BASE 一致


def load_panel() -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (close, open) 两个 日期×代码 面板（自动匹配 data/ 下最新缓存）。"""
    pool = pd.read_csv(POOL, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    closes, opens = {}, {}
    for code in pool["code"]:
        s = ("sh" if code.startswith("6") else "sz") + code
        cands = sorted(DATA.glob(f"a_{s}_daily_none_*.csv"))
        if not cands:
            continue
        d = pd.read_csv(cands[-1])
        if len(d) < 200:
            continue
        d["date"] = d["date"].astype(str)
        d = d.drop_duplicates("date").set_index("date")
        closes[code] = d["close"]
        opens[code] = d["open"]
    close = pd.DataFrame(closes).sort_index()
    openp = pd.DataFrame(opens).sort_index()
    close.index = pd.to_datetime(close.index)
    openp.index = pd.to_datetime(openp.index)
    return close, openp


def rebalance_dates(dates: pd.DatetimeIndex, freq: str) -> list[pd.Timestamp]:
    """每个月的最后一个交易日（freq=M）或每季度最后一个（freq=Q）。"""
    s = pd.Series(dates, index=dates)
    if freq == "M":
        return list(s.groupby([dates.year, dates.month]).last())
    return list(s.groupby([dates.year, dates.quarter]).last())


def factor_scores(close: pd.DataFrame, t: pd.Timestamp, kind: str) -> pd.Series:
    """在 t 日计算因子分（越大越好），只用 ≤ t 的数据。"""
    hist = close.loc[:t]
    if len(hist) < 130:
        return pd.Series(dtype=float)
    if kind.startswith("M") and kind[1:].isdigit():
        n = int(kind[1:])
        if len(hist) < n + 1:
            return pd.Series(dtype=float)
        return (hist.iloc[-1] / hist.iloc[-1 - n] - 1)
    if kind == "T60":
        ma60 = hist.tail(60).mean()
        ma120 = hist.tail(120).mean()
        ok = (hist.iloc[-1] > ma60) & (ma60 > ma120)
        # 多头排列的按 60 日动量排序，非多头给 -99（不选）
        mom = (hist.iloc[-1] / hist.iloc[-61] - 1) if len(hist) > 61 else pd.Series(0, index=close.columns)
        return mom.where(ok, -99.0)
    if kind == "RV":
        win = hist.tail(250)
        if len(win) < 120:
            return pd.Series(dtype=float)
        pct = win.rank(pct=True).iloc[-1]          # 当前价在 250 日内的分位
        ma60 = hist.tail(60).mean()
        dev = hist.iloc[-1] / ma60 - 1
        # 分位越低、偏离越负 -> 分数越高（越该买）
        return (-pct) + (-dev)
    if kind == "REV20":
        if len(hist) < 21:
            return pd.Series(dtype=float)
        return -(hist.iloc[-1] / hist.iloc[-21] - 1)     # 反向：跌得多的分高
    if kind == "REV60":
        if len(hist) < 61:
            return pd.Series(dtype=float)
        return -(hist.iloc[-1] / hist.iloc[-61] - 1)
    if kind == "LV":
        ret = hist.pct_change().tail(60)
        return -ret.std()                          # 波动越低分越高
    raise ValueError(kind)


def run_backtest(close: pd.DataFrame, openp: pd.DataFrame, kind: str, freq: str,
                 top: int, stop_ma120: bool = False) -> dict:
    dates = pd.DatetimeIndex(close.index)
    rebals = [d for d in rebalance_dates(dates, freq) if d >= dates[0]]
    ma120 = close.rolling(120).mean()

    equity, daily_ret, holdings_log = 1.0, [], []
    prev_hold: set[str] = set()
    for i, t in enumerate(rebals[:-1]):
        t_next = rebals[i + 1]
        sc = factor_scores(close, t, kind).dropna()
        sc = sc[sc > -98]
        if sc.empty:
            continue
        picks = list(sc.sort_values(ascending=False).head(top).index)

        # 持有区间：t_next 当日开盘买入（用 t 的信号），到下一个调仓日开盘卖出
        idx = dates[(dates > t) & (dates <= t_next)]
        if len(idx) == 0:
            continue
        seg_close = close.loc[idx, picks]
        seg_open = openp.loc[idx, picks]

        # 每日等权收益（按收盘价算持仓市值变化）
        rets = seg_close.pct_change()
        # t 日收盘决策、t+1 开盘买入：首日只享「开盘→收盘」，不享「t 收盘→t+1 开盘」的跳空
        rets.iloc[0] = seg_close.iloc[0] / seg_open.iloc[0] - 1
        port = rets.mean(axis=1)

        # 可选：跌破 MA120 当日按收盘减半（简化：该票当日收益记一半）
        if stop_ma120:
            below = seg_close < ma120.loc[idx, picks]
            port = (rets * np.where(below, 0.5, 1.0)).mean(axis=1)

        # 换手成本：期初换手（新增+剔除）/持仓数
        turnover = len(set(picks) - prev_hold) / max(len(picks), 1)
        cost_first = turnover * FEE
        port.iloc[0] -= cost_first

        for dt, r in port.items():
            equity *= (1 + r)
            daily_ret.append({"date": str(dt)[:10], "ret": float(r), "equity": equity})
        holdings_log.append({"date": str(t)[:10], "hold": picks, "turnover": round(turnover, 3)})
        prev_hold = set(picks)

    dr = pd.DataFrame(daily_ret)
    if dr.empty:
        return {}
    dr["date"] = pd.to_datetime(dr["date"])
    total = equity - 1
    years = (dr["date"].iloc[-1] - dr["date"].iloc[0]).days / 365.25
    ann = (1 + total) ** (1 / years) - 1 if years > 0 else 0
    dd = (dr["equity"] / dr["equity"].cummax() - 1).min()
    daily_std = dr["ret"].std()
    sharpe = (dr["ret"].mean() / daily_std * np.sqrt(252)) if daily_std > 0 else 0
    # 按调仓周期统计胜率
    period_ret = [(1 + g["ret"]).prod() - 1 for _, g in dr.groupby(pd.Grouper(key="date", freq="QE" if freq == "Q" else "ME"))]
    yearly = {str(y): round(float((1 + g["ret"]).prod() - 1) * 100, 2)
              for y, g in dr.groupby(dr["date"].dt.year)}
    return {
        "factor": kind, "freq": freq, "top": top, "stop_ma120": stop_ma120,
        "total_return_pct": round(total * 100, 2),
        "annual_pct": round(ann * 100, 2),
        "max_drawdown_pct": round(dd * 100, 2),
        "sharpe": round(float(sharpe), 2),
        "periods": len(period_ret),
        "win_rate_pct": round(float(np.mean([r > 0 for r in period_ret]) * 100), 1) if period_ret else None,
        "worst_period_pct": round(float(min(period_ret) * 100), 2) if period_ret else None,
        "best_period_pct": round(float(max(period_ret) * 100), 2) if period_ret else None,
        "avg_turnover": round(float(np.mean([h["turnover"] for h in holdings_log])), 3),
        "yearly_pct": yearly,
        "days": len(dr),
        "curve": dr[["date", "equity"]].assign(date=dr["date"].dt.strftime("%Y-%m-%d")).to_dict("records"),
    }


def benchmark_equal_weight(close: pd.DataFrame) -> dict:
    r = close.pct_change().mean(axis=1).dropna()
    eq = (1 + r).cumprod()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = eq.iloc[-1] - 1
    return {"name": "池内等权", "total_return_pct": round(total * 100, 2),
            "annual_pct": round(((1 + total) ** (1 / years) - 1) * 100, 2),
            "max_drawdown_pct": round(float((eq / eq.cummax() - 1).min() * 100), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--freq", default="M", choices=["M", "Q"])
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--factors", default="M20,M60,M120,T60,RV,LV")
    ap.add_argument("--stop-ma120", action="store_true")
    ap.add_argument("--out", default=str(OUT / "results.json"))
    a = ap.parse_args()

    close, openp = load_panel()
    print(f"面板：{close.shape[0]} 个交易日 × {close.shape[1]} 只股票"
          f"（{close.index[0]} ~ {close.index[-1]}）")
    if close.shape[1] < 30:
        print("[error] 可用股票不足 30 只，请先跑 fetch_daily_pool.py")
        return

    bench = benchmark_equal_weight(close)
    print(f"基准（池内等权）：{bench['total_return_pct']:+.2f}%  "
          f"年化 {bench['annual_pct']:+.2f}%  最大回撤 {bench['max_drawdown_pct']:.2f}%")

    rows = []
    for kind in a.factors.split(","):
        res = run_backtest(close, openp, kind.strip(), a.freq, a.top, a.stop_ma120)
        if not res:
            print(f"{kind}: 无结果")
            continue
        rows.append(res)
        print(f"{res['factor']:6s} 总收益 {res['total_return_pct']:+7.2f}%  "
              f"年化 {res['annual_pct']:+6.2f}%  回撤 {res['max_drawdown_pct']:6.2f}%  "
              f"夏普 {res['sharpe']:5.2f}  周期胜率 {res['win_rate_pct']}%  "
              f"最差 {res['worst_period_pct']}%  换手 {res['avg_turnover']}")

    out = {"meta": {"window": [str(close.index[0])[:10], str(close.index[-1])[:10]], "stocks": close.shape[1],
                    "freq": a.freq, "top": a.top, "fee_pct": FEE * 100,
                    "stop_ma120": a.stop_ma120},
           "benchmark": bench,
           "results": [{k: v for k, v in r.items() if k != "curve"} for r in rows]}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已保存：{a.out}")


if __name__ == "__main__":
    main()
