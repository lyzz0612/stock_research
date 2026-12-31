# -*- coding: utf-8 -*-
"""2026-12-31（年内最后一个交易日）盘前档位 + 09:37 实时复核。

数据：data/ 日线缓存（腾讯 newfqkline qfq，2025-09-01 ~ 2026-12-30）+ 腾讯实时快照
规则：scripts/t0_orders.py levels()/plan_text()，docs/t0-daily-routine.md 市场开关
用法（不依赖 cwd）：python3 experiments/2026-12-31_premarket/scripts/premarket.py
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import requests

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import _common as common  # noqa: E402
import market_context as mc  # noqa: E402
import t0_orders  # noqa: E402
import tech_levels  # noqa: E402

OUT = ROOT / "experiments/2026-12-31_premarket"
END = "2026-12-30"
TRADE_DATE = "2026-12-31"
GAP = 0.5
DEEP_LOW, SHALLOW_LOW = -3.0, -1.25
MIN_SPACE = 0.5
UA = {"User-Agent": "Mozilla/5.0"}

HELD = {"601168": (1800, 25.95), "000960": (1700, 21.20),
        "002156": (800, 41.60), "600711": (2000, 7.913)}
CASH = 58869.07
HARD_STOP = {"601168": 23.36, "000960": 19.08, "002156": 37.44, "600711": 7.12}
INDEX = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
         "sh000993": "全指信息", "sh000819": "有色金属", "sz399971": "中证传媒",
         "sh000813": "细分化工"}


def realtime(syms: list[str]) -> dict:
    r = requests.get("https://qt.gtimg.cn/q=" + ",".join(syms), headers=UA, timeout=15)
    r.encoding = "gbk"
    out = {}
    for seg in r.text.split(";"):
        if "=" not in seg:
            continue
        k, v = seg.split("=", 1)
        sym = k.split("_")[-1].strip()
        f = v.strip().strip('"').split("~")
        if len(f) < 40:
            continue
        try:
            out[sym] = {"name": f[1], "price": float(f[3]), "prev": float(f[4]),
                        "open": float(f[5]), "high": float(f[33]), "low": float(f[34]),
                        "time": f[30]}
        except ValueError:
            continue
    return out


def verdict(code: str, held: bool, gap: float) -> tuple[str, str]:
    if not held:
        return "无底仓，不可 T0", "T+1：日内回转必须有底仓"
    if gap >= GAP:
        return "高开→10:00 反T 判定", "缺口 ≥+0.5%，需 10:00 跌破开盘价 ≥0.3%"
    if SHALLOW_LOW >= gap >= DEEP_LOW:
        if code == "000960":
            return "低开达标但否决", "锡价仍在下跌（R3 商品锚）"
        if code == "002156":
            return "低开达标但否决", "002156 的 C 只做 −3%~−1.5%"
        return "低开修复可做", "缺口 −3.0%~−1.25%，等收回开盘价"
    return "浅缺口，不做", f"缺口 {gap:+.2f}% 浅于 −1.25%，L3 不通过"


def main() -> None:
    common.init_console()
    wl = t0_orders.load_watchlist()
    syms = [common.normalize_symbol(c) for c in wl["code"]] + list(INDEX)
    rt = realtime(syms)
    rows = []
    for _, w in wl.iterrows():
        code, name = str(w["code"]).zfill(6), w["name"]
        lv = t0_orders.levels(code, END)
        snap = tech_levels.snapshot(code, END)
        q = rt.get(common.normalize_symbol(code)) or {}
        gap = round((q["open"] / lv["prev_close"] - 1) * 100, 2) if q else None
        r = {**lv, "name": name, "priority": int(w.get("rank", 0) or len(rows) + 1),
             "held": code in HELD, "pct1": snap["pct_chg"],
             "ma5": snap["ma"]["ma5"], "ma10": snap["ma"]["ma10"],
             "ma20": snap["ma"]["ma20"], "ma60": snap["ma"]["ma60"],
             "rsi14": snap["rsi14"], "vol_vs_ma20": snap["volume_vs_ma20"],
             "space_ok": lv["space_atr"] >= MIN_SPACE}
        if q:
            r.update({"open": q["open"], "price": q["price"], "high": q["high"],
                      "low": q["low"], "gap_pct": gap, "time": q["time"],
                      "now_pct": round((q["price"] / lv["prev_close"] - 1) * 100, 2)})
            r["verdict"], r["why"] = verdict(code, code in HELD, gap)
        r["plan"], r["how"], r["when"] = t0_orders.plan_text(r)
        rows.append(r)

    pos = []
    for code, (shares, cost) in HELD.items():
        r = next(x for x in rows if x["code"] == code)
        px = r.get("price", r["prev_close"])
        pos.append({"code": code, "name": r["name"], "shares": shares, "cost": cost,
                    "close_prev": r["prev_close"], "price": px,
                    "float_pct": round((px / cost - 1) * 100, 2),
                    "day_pnl": round((px - r["prev_close"]) * shares, 2),
                    "mv": round(px * shares, 2), "hard_stop": HARD_STOP[code],
                    "stop_buffer_pct": round((px / HARD_STOP[code] - 1) * 100, 2),
                    "gap_pct": r.get("gap_pct"), "now_pct": r.get("now_pct"),
                    "low": r.get("low"), "high": r.get("high")})
    mv = sum(p["mv"] for p in pos)
    assets = mv + CASH
    idx = {}
    for s, n in INDEX.items():
        q = rt.get(s) or {}
        if not q:
            continue
        idx[s] = {"name": n, **{k: q[k] for k in ("price", "prev", "open", "high", "low", "time")},
                  "gap_pct": round((q["open"] / q["prev"] - 1) * 100, 2),
                  "now_pct": round((q["price"] / q["prev"] - 1) * 100, 2)}

    up = sum(1 for r in rows if (r.get("pct1") or 0) > 0)
    result = {
        "meta": {"trade_date": TRADE_DATE, "data_end": END,
                 "snapshot_time": rt.get("sh000001", {}).get("time"),
                 "max_orders": 2, "breadth_13_prev": round(up / len(rows) * 100, 1),
                 "fee_pct": 0.112, "slippage": False,
                 "note": "12-30 预案若执行：601168/600711 区间单成交、000960 20.30 减 500 股；"
                         "state 未记账，待确认"},
        "indices": idx, "pool": rows, "positions": pos,
        "portfolio": {"market_value": round(mv, 2), "cash": CASH, "assets": round(assets, 2),
                      "position_pct": round(mv / assets * 100, 1),
                      "day_pnl": round(sum(p["day_pnl"] for p in pos), 2),
                      "float_amt": round(mv - sum(p["shares"] * p["cost"] for p in pos), 2),
                      "float_pct": round((mv / sum(p["shares"] * p["cost"] for p in pos) - 1) * 100, 2)},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

    cols = ["priority", "code", "name", "prev_close", "pct1", "open", "price", "gap_pct", "now_pct",
            "high", "low", "atr", "atr_pct", "sup", "res", "buy", "sell", "space_atr",
            "cover_px", "target_c", "ma5", "ma10", "ma20", "ma60", "rsi14", "vol_vs_ma20",
            "held", "space_ok", "verdict"]
    with (OUT / f"premarket_{TRADE_DATE}.csv").open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=cols)
        wr.writeheader()
        for r in rows:
            wr.writerow({k: r.get(k) for k in cols})

    print(f"== {TRADE_DATE} {result['meta']['snapshot_time']}（昨收 {END}）==")
    print(f"{'代码':7s}{'名称':10s}{'昨收':>7s}{'开盘':>7s}{'缺口':>7s}{'现价':>7s}{'现涨跌':>7s}"
          f"{'买':>7s}{'卖':>7s}{'空间':>5s}{'判定'}")
    for r in rows:
        print(f"{r['code']:7s}{r['name'][:5]:10s}{r['prev_close']:7.2f}{r.get('open', 0):7.2f}"
              f"{r.get('gap_pct') or 0:+7.2f}{r.get('price', 0):7.2f}{r.get('now_pct') or 0:+7.2f}"
              f"{r['buy']:7.2f}{r['sell']:7.2f}{r['space_atr']:5.1f}  {r.get('verdict', '')}")
    p = result["portfolio"]
    print(f"\n持仓 {p['market_value']:.0f} / 现金 {CASH:.2f} / 总资产 {p['assets']:.2f}"
          f" / 仓位 {p['position_pct']}% / 浮亏 {p['float_amt']:.0f}({p['float_pct']}%)"
          f" / 当日 {p['day_pnl']:+.0f}")
    for x in pos:
        print(f"  {x['code']} {x['name'][:4]:5s} {x['price']:7.2f} 浮{x['float_pct']:+6.2f}% "
              f"当日{x['day_pnl']:+7.0f} 低{x['low']:.2f} 距硬线{x['stop_buffer_pct']:+.2f}%")


if __name__ == "__main__":
    main()
