# -*- coding: utf-8 -*-
"""2026-12-24 盘前/开盘快照：13 只重点股档位、缺口分档、持仓与明日约束。

取数：腾讯 fqkline 日线（已由 scripts/tmp/fetch_tx_daily.py 落到 data/ 缓存）
      + 腾讯实时快照 qt.gtimg.cn（开盘价与现价）
规则：scripts/t0_orders.py levels() + docs/t0-daily-routine.md 分档。
用法：python3 experiments/2026-12-24_premarket/scripts/premarket.py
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

import t0_orders  # noqa: E402

OUT = ROOT / "experiments/2026-12-24_premarket"
END = "2026-12-23"          # 基准日（昨收）
TRADE_DATE = "2026-12-24"
GAP = 0.5
MIN_SPACE = 0.5
UA = {"User-Agent": "Mozilla/5.0"}
HELD = {"601168": (1800, 25.95), "000960": (1700, 21.20),
        "002156": (800, 41.60), "600711": (2000, 7.913)}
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


def main() -> None:
    wl = t0_orders.load_watchlist()
    syms = [("sh" if c.startswith("6") else "sz") + c for c in wl["code"]]
    rt = realtime(syms + list(INDEX))
    rows = []
    for _, w in wl.iterrows():
        code, name = w["code"], w["name"]
        lv = t0_orders.levels(code, END)
        q = rt.get(("sh" if code.startswith("6") else "sz") + code, {})
        open_px = q.get("open") or 0.0
        gap = round((open_px / lv["prev_close"] - 1) * 100, 2) if open_px else None
        if gap is None or open_px == 0:
            tier, action = "未开盘", "等 09:30 开盘价"
        elif gap >= GAP:
            tier = "高开"
            if code == "000969":
                action = "10:00 跌破开盘价 → 反T；否则挂区间单"
            elif code not in HELD:
                action = "无底仓，反T 不可执行，只观察"
            else:
                action = f"10:00 跌破开盘价 {open_px:.2f} ≥0.3% → 反T 卖出，回补 {lv['cover_px']:.2f}"
        elif gap <= -GAP:
            tier = "低开"
            action = (f"09:35~10:00 收回开盘价 {open_px:.2f} → 买入，目标 {lv['target_c']:.2f}"
                      if code in HELD else "无底仓，低开修复不可执行")
        else:
            tier = "平开"
            if lv["space_atr"] < MIN_SPACE:
                action = f"空间仅 {lv['space_atr']}ATR，不做"
            elif code not in HELD:
                action = f"空间 {lv['space_atr']}ATR 达标但无底仓，只观察"
            else:
                action = f"挂 买 {lv['buy']:.2f} / 卖 {lv['sell']:.2f}"
        held = code in HELD
        shares, cost = HELD.get(code, (0, None))
        rows.append({
            "code": code, "name": name, "held": held,
            "prev_close": lv["prev_close"], "atr": lv["atr"],
            "support": lv["sup"], "resistance": lv["res"],
            "buy": lv["buy"], "sell": lv["sell"], "space_atr": lv["space_atr"],
            "cover_px": lv["cover_px"], "target_c": lv["target_c"],
            "open": open_px, "gap_pct": gap, "tier": tier, "action": action,
            "t0_shares": int(shares / 300) * 100 if held else 0,
            "avg_cost": cost,
            "protect_10pct": round(cost * 0.9, 2) if cost else None,
            "float_pct": round((q["price"] / cost - 1) * 100, 2) if cost and q else None,
        })

    idx = {s: {k: v for k, v in rt[s].items()} for s in INDEX if s in rt}
    for s, v in idx.items():
        v["gap_pct"] = round((v["open"] / v["prev"] - 1) * 100, 2)
        v["now_pct"] = round((v["price"] / v["prev"] - 1) * 100, 2)
    ups = sum(1 for r in rows if (r["gap_pct"] or 0) > 0)
    breadth = round(ups / len(rows) * 100, 1)

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / f"premarket_{TRADE_DATE}.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    result = {
        "meta": {"trade_date": TRADE_DATE, "data_end": END,
                 "fee_pct": 0.112, "slippage": False,
                 "max_orders": 1 if breadth <= 25 else 2,
                 "breadth_13": breadth,
                 "snapshot_time": rt.get("sh000001", {}).get("time", ""),
                 "source": "tencent qt.gtimg.cn 实时 + tencent fqkline 日线 qfq"},
        "indices": idx, "rows": rows,
    }
    (OUT / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(f"快照 {result['meta']['snapshot_time']}  13 只开盘上涨 {ups}/{len(rows)}  "
          f"宽度 {breadth}%  上限 {result['meta']['max_orders']} 笔")
    for r in rows:
        print(f"{r['code']} {r['name'][:4]:5s} 昨{r['prev_close']:8.2f} 开{r['open']:8.2f} "
              f"{r['tier']:3s}{r['gap_pct']:+6.2f}% 空间{r['space_atr']:4.1f}ATR | {r['action']}")


if __name__ == "__main__":
    main()
