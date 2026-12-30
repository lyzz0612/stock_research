# -*- coding: utf-8 -*-
"""2026-12-30 盘中（09:37）复核：把实时缺口/价格对到盘前档位，给今日动作判定。

用法（不依赖 cwd）：python3 experiments/2026-12-30_premarket/scripts/intraday.py
输出：intraday_2026-12-30.csv、intraday.json（同目录）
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
import t0_orders  # noqa: E402

OUT = ROOT / "experiments/2026-12-30_premarket"
END = "2026-12-29"
TRADE_DATE = "2026-12-30"
UA = {"User-Agent": "Mozilla/5.0"}
GAP = 0.5
DEEP_LOW = -3.0        # L3：低开修复只做 −3.0% ~ −1.25%
SHALLOW_LOW = -1.25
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
                        "time": f[30], "volume_lots": float(f[6] or 0)}
        except ValueError:
            continue
    return out


def verdict(r: dict) -> tuple[str, str]:
    """返回 (判定, 依据)。"""
    gap = r["gap_pct"]
    if r["code"] in HELD:
        if gap >= GAP:
            return "高开→10:00 反T 判定", "缺口 ≥+0.5%，需 10:00 跌破开盘价 ≥0.3%"
        if gap <= SHALLOW_LOW and gap >= DEEP_LOW:
            if r["code"] == "000960":
                return "低开达标但否决", "锡价仍在下跌（21 日 −4.27%、分位 5%），商品锚票不做 C"
            if r["code"] == "002156":
                return "低开达标但否决", "002156 的 C 只做 −3%~−1.5%，今日 −0.97% 不在此区间"
            return "低开修复可做", "缺口在 −3.0%~−1.25%，等 09:35~10:00 收回开盘价"
        return "浅缺口，不做", f"缺口 {gap:+.2f}% 浅于 −1.25%，L3 门槛不通过"
    return "无底仓，不可 T0", "T+1 约束：日内回转必须有底仓"


def main() -> None:
    common.init_console()
    wl = t0_orders.load_watchlist()
    syms = [common.normalize_symbol(c) for c in wl["code"]] + list(INDEX)
    rt = realtime(syms)
    rows = []
    for _, w in wl.iterrows():
        code, name = str(w["code"]).zfill(6), w["name"]
        lv = t0_orders.levels(code, END)
        q = rt.get(common.normalize_symbol(code)) or {}
        if not q:
            continue
        gap = round((q["open"] / lv["prev_close"] - 1) * 100, 2)
        r = {**lv, "name": name, "held": code in HELD,
             "open": q["open"], "price": q["price"], "high": q["high"], "low": q["low"],
             "gap_pct": gap, "now_pct": round((q["price"] / lv["prev_close"] - 1) * 100, 2),
             "time": q["time"]}
        r["verdict"], r["why"] = verdict(r)
        rows.append(r)

    pos = []
    for code, (shares, cost) in HELD.items():
        r = next(x for x in rows if x["code"] == code)
        pos.append({
            "code": code, "name": r["name"], "shares": shares, "cost": cost,
            "price": r["price"], "float_pct": round((r["price"] / cost - 1) * 100, 2),
            "day_pnl": round((r["price"] - r["prev_close"]) * shares, 2),
            "mv": round(r["price"] * shares, 2),
            "hard_stop": HARD_STOP[code],
            "stop_buffer_pct": round((r["price"] / HARD_STOP[code] - 1) * 100, 2),
            "gap_pct": r["gap_pct"], "now_pct": r["now_pct"],
            "low": r["low"], "high": r["high"],
            "hit_buy": bool(r["low"] <= r["buy"]),
            "hit_sell": bool(r["high"] >= r["sell"]),
        })
    mv = sum(p["mv"] for p in pos)
    assets = mv + CASH
    idx = {s: {"name": n, **{k: v for k, v in (rt.get(s) or {}).items()
                             if k in ("price", "prev", "open", "high", "low", "time")}}
           for s, n in INDEX.items()}
    for s, v in idx.items():
        if v.get("prev"):
            v["gap_pct"] = round((v["open"] / v["prev"] - 1) * 100, 2)
            v["now_pct"] = round((v["price"] / v["prev"] - 1) * 100, 2)

    out = {"meta": {"trade_date": TRADE_DATE, "snapshot_time": rt.get("sh000001", {}).get("time"),
                    "data_end": END, "rule": "L3 低开 −3.0~−1.25%；高开 +0.5% 反T；T0 需底仓"},
           "indices": idx, "pool": rows, "positions": pos,
           "portfolio": {"market_value": round(mv, 2), "cash": CASH, "assets": round(assets, 2),
                         "position_pct": round(mv / assets * 100, 1),
                         "day_pnl": round(sum(p["day_pnl"] for p in pos), 2),
                         "float_amt": round(mv - sum(p["shares"] * p["cost"] for p in pos), 2),
                         "float_pct": round((mv / sum(p["shares"] * p["cost"] for p in pos) - 1) * 100, 2)}}

    (OUT / "intraday.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str) + "\n",
                                       encoding="utf-8")
    cols = ["code", "name", "prev_close", "open", "price", "gap_pct", "now_pct", "high", "low",
            "buy", "sell", "cover_px", "target_c", "space_atr", "held", "verdict"]
    with (OUT / f"intraday_{TRADE_DATE}.csv").open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=cols)
        wr.writeheader()
        for r in rows:
            wr.writerow({k: r.get(k) for k in cols})

    print(f"== {TRADE_DATE} {out['meta']['snapshot_time']} 盘中复核（昨收 {END}）==")
    print(f"{'代码':7s}{'名称':10s}{'开盘':>7s}{'现价':>7s}{'缺口':>7s}{'现涨跌':>7s}"
          f"{'买':>7s}{'卖':>7s}{'判定'}")
    for r in rows:
        print(f"{r['code']:7s}{r['name'][:5]:10s}{r['open']:7.2f}{r['price']:7.2f}"
              f"{r['gap_pct']:+7.2f}{r['now_pct']:+7.2f}{r['buy']:7.2f}{r['sell']:7.2f}  {r['verdict']}")
    p = out["portfolio"]
    print(f"\n持仓市值 {p['market_value']:.0f} / 总资产 {p['assets']:.2f} / 仓位 {p['position_pct']}%"
          f" / 浮亏 {p['float_amt']:.0f}({p['float_pct']}%) / 当日 {p['day_pnl']:+.0f}")
    for x in pos:
        print(f"  {x['code']} {x['name'][:4]:5s} {x['price']:7.2f} 浮{x['float_pct']:+6.2f}% "
              f"当日{x['day_pnl']:+7.0f} 低{x['low']:.2f} 距硬线{x['stop_buffer_pct']:+.2f}% "
              f"触及买点{'是' if x['hit_buy'] else '否'} 触及卖点{'是' if x['hit_sell'] else '否'}")


if __name__ == "__main__":
    main()
