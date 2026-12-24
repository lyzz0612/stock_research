# -*- coding: utf-8 -*-
"""全市场宽度 / 情绪快照（数据源 dpyt.org 公开 API，原始数据来自东方财富、腾讯）。

替代原「13 只池内宽度」的小样本口径：一次拿到全市场 5,500+ 只的涨跌幅与成交额，
输出宽度、涨跌停家数、成交额与环比、成交额集中度、等权与市值加权背离。

用法（仓库根目录）:
  python3 scripts/market_breadth.py            # 文本摘要
  python3 scripts/market_breadth.py --json     # 机器可读
  python3 scripts/market_breadth.py --save     # 另存 data/breadth_YYYY-MM-DD_HHMM.json

注意：该接口只有「涨跌幅 + 成交额」，**没有主力/大单净流入**；
      "资金流"只能用成交额与涨跌方向做代理，不能替代龙虎榜或主力净额。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import requests

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
DATA = ROOT / "data"
BASE = "https://dpyt.org/api/heatmap"
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://dpyt.org/a/all"}


def _get(path: str, timeout: int = 30) -> dict:
    r = requests.get(f"{BASE}/{path}", headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def snapshot(market: str = "all") -> dict:
    ov = _get("overview?period=day&size=turnover")
    dist = _get("overview?period=day&section=distribution")["distribution"]
    turn = _get("overview?period=day&section=turnover")["turnover"]
    quotes = _get(f"quotes?period=day&market={market}", timeout=60)["quotes"]

    vals = [v for v in quotes.values() if v.get("price")]
    up = sum(1 for v in vals if v["dayChangePct"] > 0)
    dn = sum(1 for v in vals if v["dayChangePct"] < 0)
    flat = len(vals) - up - dn
    lu = sum(1 for v in vals if v["price"] >= v.get("limitUp", 1e9) - 1e-6)
    ld = sum(1 for v in vals if v["price"] <= v.get("limitDown", -1e9) + 1e-6)

    amounts = sorted((v["turnoverAmount"] for v in vals), reverse=True)
    total_amt = sum(amounts) or 1
    top10pct = sum(amounts[: max(1, len(amounts) // 10)]) / total_amt * 100

    eq = sum(v["dayChangePct"] for v in vals) / len(vals)              # 等权
    capw = next((m["changePct"] for m in ov["markets"] if m["market"] == market), None)  # 指数量纲
    by_mkt = {m["market"]: m for m in ov["markets"]}

    return {
        "asof": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_updated": ov.get("updatedAt"),
        "market": market,
        "stock_count": len(vals),
        "advance": dist["advanceCount"], "decline": dist["declineCount"],
        "flat": dist["flatCount"],
        "breadth_pct": round(dist["advanceCount"] / max(1, dist["advanceCount"] + dist["declineCount"] + dist["flatCount"]) * 100, 1),
        "up": up, "down": dn, "flat_quote": flat,
        "limit_up": lu, "limit_down": ld,
        "advance_pct_quote": round(up / max(1, len(vals)) * 100, 1),
        "turnover_yi": round(turn["turnoverAmount"] / 1e8, 0),
        "turnover_prev_yi": round(turn["turnoverPreviousAmount"] / 1e8, 0),
        "turnover_chg_pct": round((turn["turnoverAmount"] / turn["turnoverPreviousAmount"] - 1) * 100, 1)
        if turn.get("turnoverPreviousAmount") else None,
        "top10pct_turnover_share_pct": round(top10pct, 1),
        "median_day_pct": round(sorted(v["dayChangePct"] for v in vals)[len(vals) // 2], 2),
        "equal_weight_pct": round(eq, 2),
        "index_pct": {k: by_mkt[k]["changePct"] for k in ("all", "sse", "szse", "hs300") if k in by_mkt},
        "cap_vs_equal_gap": round((capw - eq), 2) if capw is not None else None,
    }


def print_text(s: dict) -> None:
    print(f"=== 全市场宽度快照（{s['asof']}，源更新 {s['source_updated']}）===")
    print(f"样本 {s['stock_count']} 只 | 涨 {s['advance']} 跌 {s['decline']} 平 {s['flat']} "
          f"→ **宽度 {s['breadth_pct']}%**")
    print(f"涨停 {s['limit_up']} 家 / 跌停 {s['limit_down']} 家 | 中位涨跌 {s['median_day_pct']:+.2f}% "
          f"| 等权 {s['equal_weight_pct']:+.2f}%")
    print(f"成交额 {s['turnover_yi']:.0f} 亿（前一日 {s['turnover_prev_yi']:.0f} 亿，"
          f"环比 {s['turnover_chg_pct']:+.1f}%）| 前 10% 股票占成交额 {s['top10pct_turnover_share_pct']}%")
    idx = s["index_pct"]
    print("指数: " + "  ".join(f"{k} {v:+.2f}%" for k, v in idx.items())
          + f"  | 市值加权与等权差 {s['cap_vs_equal_gap']:+.2f}pp")
    print("\n提示: 该接口无主力/大单净流入，仅涨跌幅与成交额；资金强度需自行构造代理。")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="全市场宽度与情绪快照")
    ap.add_argument("--market", default="all")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args(argv)
    s = snapshot(a.market)
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print_text(s)
    if a.save:
        DATA.mkdir(parents=True, exist_ok=True)
        p = DATA / f"breadth_{datetime.now():%Y-%m-%d_%H%M}.json"
        p.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n已保存 {p.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
