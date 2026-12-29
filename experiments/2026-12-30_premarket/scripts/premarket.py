# -*- coding: utf-8 -*-
"""2026-12-30 盘前快照：13 只重点股档位、持仓浮盈、市场开关与额度。

数据：data/ 日线缓存（腾讯 newfqkline 前复权，2025-09-01 ~ 2026-12-29）
      指数缓存（腾讯 ifzq，2025-11 ~ 2026-12-29）
规则：scripts/t0_orders.py 的 levels()/plan_text()，docs/t0-daily-routine.md 的市场开关。
用法（不依赖 cwd）：python3 experiments/2026-12-30_premarket/scripts/premarket.py
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import _common as common  # noqa: E402
import market_context as mc  # noqa: E402
import t0_orders  # noqa: E402
import tech_levels  # noqa: E402

OUT = ROOT / "experiments/2026-12-30_premarket"
END = "2026-12-29"          # 基准日（上一交易日收盘）
TRADE_DATE = "2026-12-30"
GAP = 0.5
MIN_SPACE = 0.5
FEE_PCT = 0.112

# 持仓（state/positions.csv，12-23 建仓后未调仓）
HELD = {"601168": (1800, 25.95), "000960": (1700, 21.20),
        "002156": (800, 41.60), "600711": (2000, 7.913)}
CASH = 58869.07
HARD_STOP = {"601168": 23.36, "000960": 19.08, "002156": 37.44, "600711": 7.12}

INDEX = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
         "sh000993": "全指信息", "sh000819": "有色金属", "sz399971": "中证传媒",
         "sh000813": "细分化工"}


def profit_ratio(code: str, win: int = 250) -> float | None:
    """获利盘比例：过去 win 日成交量中，成本低于现价的占比（近似筹码分布）。"""
    sym = common.normalize_symbol(code)
    path = common.find_covering_cache("a", sym, "daily", "qfq", END, END)
    if path is None:
        return None
    d = pd.read_csv(path).sort_values("date")
    d = d[d["date"].astype(str) <= END]
    if len(d) <= win:
        return None
    seg = d.tail(win)
    tot = seg["volume"].sum()
    if tot <= 0:
        return None
    return round(float(seg.loc[seg["close"] < d["close"].iloc[-1], "volume"].sum() / tot * 100), 1)


def index_snapshot() -> dict:
    out = {}
    for sym, name in INDEX.items():
        df, _ = mc.load_index(sym, END)
        d = df[df["date"] <= END].reset_index(drop=True)
        close = d["close"].astype(float)
        high20 = close.tail(20).max()
        out[sym] = {
            "name": name, "close": round(float(close.iloc[-1]), 2),
            "pct1": round(float(close.iloc[-1] / close.iloc[-2] - 1) * 100, 2),
            "pct5": round(float(close.iloc[-1] / close.iloc[-6] - 1) * 100, 2),
            "pct20": round(float(close.iloc[-1] / close.iloc[-21] - 1) * 100, 2),
            "dd20": round(float(close.iloc[-1] / high20 - 1) * 100, 2),
        }
    return out


def main() -> None:
    common.init_console()
    wl = t0_orders.load_watchlist()
    rows = []
    for _, w in wl.iterrows():
        code, name = str(w["code"]).zfill(6), w["name"]
        r = t0_orders.levels(code, END)
        snap = tech_levels.snapshot(code, END)
        r.update({
            "name": name, "priority": int(w.get("rank", 0) or len(rows) + 1),
            "pct1": snap["pct_chg"],
            "ma5": snap["ma"]["ma5"],
            "ma10": snap["ma"]["ma10"], "ma20": snap["ma"]["ma20"],
            "ma60": snap["ma"]["ma60"],
            "above_ma20": bool(snap["ma"]["ma20"] and snap["close"] > snap["ma"]["ma20"]),
            "high20": snap["recent_high_low"]["20d"]["high"],
            "low20": snap["recent_high_low"]["20d"]["low"],
            "low5": snap["recent_high_low"]["5d"]["low"],
            "high5": snap["recent_high_low"]["5d"]["high"],
            "high60": snap["recent_high_low"]["60d"]["high"],
            "rsi14": snap["rsi14"], "vol_vs_ma20": snap["volume_vs_ma20"],
            "profit_ratio": profit_ratio(code),
            "held": code in HELD,
        })
        r["space_ok"] = r["space_atr"] >= MIN_SPACE
        r["plan"], r["how"], r["when"] = t0_orders.plan_text(r)
        rows.append(r)

    held_rows = []
    for code, (shares, cost) in HELD.items():
        r = next(x for x in rows if x["code"] == code)
        px = r["prev_close"]
        mv = shares * px
        held_rows.append({
            "code": code, "name": r["name"], "shares": shares, "cost": cost, "close": px,
            "mv": round(mv, 2), "float_pct": round((px / cost - 1) * 100, 2),
            "float_amt": round((px - cost) * shares, 2),
            "weight_pct": round(mv / (sum(s * next(y["prev_close"] for y in rows if y["code"] == c)
                                          for c, (s, _) in HELD.items()) + CASH) * 100, 1),
            "hard_stop": HARD_STOP[code],
            "dist_stop_pct": round((px / HARD_STOP[code] - 1) * 100, 2),
            "ma20": r["ma20"], "ma60": r["ma60"], "atr_pct": r["atr_pct"],
            "profit_ratio": r["profit_ratio"], "buy": r["buy"], "sell": r["sell"],
            "cover": r["cover_px"], "target_c": r["target_c"], "space_atr": r["space_atr"],
        })

    mv_total = sum(h["mv"] for h in held_rows)
    cost_total = sum(h["shares"] * h["cost"] for h in held_rows)
    assets = mv_total + CASH
    up = sum(1 for r in rows if r["pct1"] > 0)
    breadth = round(up / len(rows) * 100, 1)
    idx = index_snapshot()

    alerts = []
    if idx["sh000001"]["pct1"] <= -1.5:
        alerts.append("上证前一日跌 ≤ −1.5%：今日所有低开票不做多T")
    if breadth <= 25:
        alerts.append(f"池内宽度 {breadth}% ≤ 25%：今日最多 1 笔")
    if idx["sh000001"]["dd20"] <= -5:
        alerts.append("上证距 20 日高点 ≤ −5%：单票仓位减半")
    quota = 1 if breadth <= 25 else 2

    result = {
        "meta": {
            "trade_date": TRADE_DATE, "data_end": END, "fee_pct": FEE_PCT, "slippage": False,
            "max_orders": quota, "breadth_13": breadth, "up": up, "down": len(rows) - up,
            "source": "tencent newfqkline 日线 qfq + tencent ifzq 指数（缓存 data/）",
            "note": "12-24~12-29 无逐日复盘留档，按底仓未动、T0 0 笔重算持仓",
        },
        "indices": idx,
        "alerts": alerts,
        "portfolio": {
            "market_value": round(mv_total, 2), "cash": CASH,
            "assets": round(assets, 2), "cost": round(cost_total, 2),
            "position_pct": round(mv_total / assets * 100, 1),
            "float_amt": round(mv_total - cost_total, 2),
            "float_pct": round((mv_total / cost_total - 1) * 100, 2),
        },
        "positions": held_rows,
        "pool": rows,
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

    cols = ["priority", "code", "name", "prev_close", "pct1", "atr", "atr_pct", "sup", "res",
            "buy", "sell", "space_atr", "cover_px", "target_c", "ma5", "ma10", "ma20", "ma60",
            "rsi14", "vol_vs_ma20", "profit_ratio", "high20", "low20", "held", "space_ok"]
    with (OUT / f"premarket_{TRADE_DATE}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in cols})

    print(f"== {TRADE_DATE} 盘前（基准日 {END} 收盘）==")
    print(f"池内宽度 {up}涨{len(rows) - up}跌 = {breadth}% → 今日上限 {quota} 笔；市场开关 {alerts or '无'}")
    p = result["portfolio"]
    print(f"持仓市值 {p['market_value']:.0f} / 现金 {p['cash']:.2f} / 总资产 {p['assets']:.2f}"
          f" / 仓位 {p['position_pct']}% / 浮亏 {p['float_amt']:.0f}（{p['float_pct']}%）")
    print(f"{'代码':6s}{'名称':10s}{'昨收':>7s}{'ATR%':>6s}{'支撑':>7s}{'阻力':>7s}"
          f"{'买':>7s}{'卖':>7s}{'空间':>6s}{'MA20':>7s}{'获利盘':>7s}")
    for r in rows:
        print(f"{r['code']:6s}{r['name'][:5]:10s}{r['prev_close']:7.2f}{r['atr_pct']:6.1f}"
              f"{r['sup']:7.2f}{r['res']:7.2f}{r['buy']:7.2f}{r['sell']:7.2f}"
              f"{r['space_atr']:6.1f}{r['ma20']:7.2f}{(r['profit_ratio'] or 0):7.1f}")


if __name__ == "__main__":
    main()
