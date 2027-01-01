# -*- coding: utf-8 -*-
"""2027-01-04（2027 年首个交易日）盘前档位与持仓快照。

2027-01-01 为元旦休市（本文件生成日），无实时行情，全部基于 2026-12-31 收盘。
用法（不依赖 cwd）：python3 experiments/2027-01-04_preopen/scripts/preopen.py
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import _common as common  # noqa: E402
import market_context as mc  # noqa: E402
import t0_orders  # noqa: E402
import tech_levels  # noqa: E402

OUT = ROOT / "experiments/2027-01-04_preopen"
END = "2026-12-31"
TRADE_DATE = "2027-01-04"
HELD = {"601168": (1800, 25.95), "000960": (1700, 21.20),
        "002156": (800, 41.60), "600711": (2000, 7.913)}
CASH = 58869.07
HARD_STOP = {"601168": 23.36, "000960": 19.08, "002156": 37.44, "600711": 7.12}
INDEX = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
         "sh000993": "全指信息", "sh000819": "有色金属", "sh000987": "全指材料",
         "sh000992": "全指金融"}


def main() -> None:
    common.init_console()
    wl = t0_orders.load_watchlist()
    rows = []
    for _, w in wl.iterrows():
        code, name = str(w["code"]).zfill(6), w["name"]
        lv = t0_orders.levels(code, END)
        snap = tech_levels.snapshot(code, END)
        r = {**lv, "name": name, "held": code in HELD, "pct1": snap["pct_chg"],
             "ma5": snap["ma"]["ma5"], "ma10": snap["ma"]["ma10"],
             "ma20": snap["ma"]["ma20"], "ma60": snap["ma"]["ma60"],
             "rsi14": snap["rsi14"], "vol_vs_ma20": snap["volume_vs_ma20"],
             "high20": snap["recent_high_low"]["20d"]["high"],
             "low20": snap["recent_high_low"]["20d"]["low"]}
        r["plan"], r["how"], r["when"] = t0_orders.plan_text(r)
        rows.append(r)

    pos = []
    for code, (shares, cost) in HELD.items():
        r = next(x for x in rows if x["code"] == code)
        px = r["prev_close"]
        pos.append({"code": code, "name": r["name"], "shares": shares, "cost": cost,
                    "close": px, "mv": round(px * shares, 2),
                    "float_pct": round((px / cost - 1) * 100, 2),
                    "float_amt": round((px - cost) * shares, 2),
                    "hard_stop": HARD_STOP[code],
                    "stop_buffer_pct": round((px / HARD_STOP[code] - 1) * 100, 2),
                    "ma5": r["ma5"], "ma10": r["ma10"], "ma20": r["ma20"], "ma60": r["ma60"],
                    "buy": r["buy"], "sell": r["sell"], "space_atr": r["space_atr"],
                    "low20": r["low20"]})
    mv = sum(p["mv"] for p in pos)
    cost = sum(p["shares"] * p["cost"] for p in pos)
    assets = mv + CASH

    idx = {}
    for sym, name in INDEX.items():
        df, _ = mc.load_index(sym, END)
        d = df[df["date"] <= END].reset_index(drop=True)
        c = d["close"].astype(float)
        idx[sym] = {"name": name, "close": round(float(c.iloc[-1]), 2),
                    "pct1": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2),
                    "pct5": round(float(c.iloc[-1] / c.iloc[-6] - 1) * 100, 2),
                    "pct20": round(float(c.iloc[-1] / c.iloc[-21] - 1) * 100, 2),
                    "dd20": round(float(c.iloc[-1] / c.tail(20).max() - 1) * 100, 2)}

    up = sum(1 for r in rows if r["pct1"] > 0)
    result = {"meta": {"trade_date": TRADE_DATE, "data_end": END,
                       "generated": "2027-01-01（元旦休市）", "max_orders": 2,
                       "breadth_13_prev": round(up / len(rows) * 100, 1),
                       "fee_pct": 0.112, "slippage": False,
                       "note": "12-31 预案若执行：000960 20.30~20.50 减 400 股（今高 20.79）；state 未记账"},
              "indices": idx, "pool": rows, "positions": pos,
              "portfolio": {"market_value": round(mv, 2), "cash": CASH, "assets": round(assets, 2),
                            "cost": round(cost, 2), "position_pct": round(mv / assets * 100, 1),
                            "float_amt": round(mv - cost, 2),
                            "float_pct": round((mv / cost - 1) * 100, 2),
                            "day_pnl_1231": round(sum((p["close"] - p["prev"] if False else 0) for p in pos), 2)}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    cols = ["code", "name", "prev_close", "pct1", "atr", "atr_pct", "sup", "res", "buy", "sell",
            "space_atr", "ma5", "ma10", "ma20", "ma60", "rsi14", "vol_vs_ma20", "high20", "low20",
            "held"]
    with (OUT / f"preopen_{TRADE_DATE}.csv").open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=cols)
        wr.writeheader()
        for r in rows:
            wr.writerow({k: r.get(k) for k in cols})

    print(f"== {TRADE_DATE} 盘前档位（基准 {END} 收盘，元旦休市）==")
    print(f"{'代码':7s}{'名称':10s}{'收盘':>8s}{'当日':>7s}{'ATR%':>6s}{'支撑':>7s}{'阻力':>7s}"
          f"{'买':>7s}{'卖':>7s}{'空间':>5s}{'MA20':>7s}{'MA60':>7s}")
    for r in rows:
        print(f"{r['code']:7s}{r['name'][:5]:10s}{r['prev_close']:8.2f}{r['pct1']:+7.2f}"
              f"{r['atr_pct']:6.1f}{r['sup']:7.2f}{r['res']:7.2f}{r['buy']:7.2f}{r['sell']:7.2f}"
              f"{r['space_atr']:5.1f}{r['ma20']:7.2f}{r['ma60']:7.2f}")
    p = result["portfolio"]
    print(f"\n市值 {p['market_value']:.0f} / 现金 {CASH:.2f} / 总资产 {p['assets']:.2f}"
          f" / 仓位 {p['position_pct']}% / 浮动 {p['float_amt']:+.0f}（{p['float_pct']:+.2f}%）")
    for x in pos:
        print(f"  {x['code']} {x['name'][:4]:5s} {x['close']:7.2f} {x['float_pct']:+6.2f}% "
              f"市值{x['mv']:8.0f} 距硬线{x['stop_buffer_pct']:+6.2f}% 20日低{x['low20']:.2f}")
    print(f"\n12-31 池内宽度 {up}/{len(rows)} = {result['meta']['breadth_13_prev']}%")


if __name__ == "__main__":
    main()
