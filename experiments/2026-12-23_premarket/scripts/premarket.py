# -*- coding: utf-8 -*-
"""2026-12-23 盘前快照：市场、13 只重点股档位与四只持仓的可执行边界。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import market_context as mc
import t0_forecast
import t0_orders

OUT = ROOT / "experiments/2026-12-23_premarket"
END = "2026-12-22"
TRADE_DATE = "2026-12-23"
B_MIN = {"603799": 1.2, "601168": 1.2, "000960": 1.2, "000969": 1.0,
         "002156": 1.2, "002241": 1.0, "002517": 1.2, "002532": 1.2,
         "002558": 0.8, "600563": 1.2, "600711": 1.2, "600988": 1.2,
         "601233": None}
# 腾讯 09:25 集合竞价快照，固定留档，避免复现时混入后续行情。
OPENING_0925 = {"603799": 33.69, "601168": 25.70, "000960": 20.90,
                "000969": 15.70, "002156": 40.25, "002241": 23.28,
                "002517": 15.79, "002532": 10.33, "002558": 18.87,
                "600563": 112.50, "600711": 7.89, "600988": 34.92,
                "601233": 19.88}
INDEX_OPEN_0925 = {"sh000001": 3592.74, "sh000993": 7542.34,
                   "sh000819": 6642.84, "sz399971": 1105.72}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    watch = pd.read_csv(ROOT / "state/t0_focus_watchlist.csv", encoding="utf-8-sig")
    watch["code"] = watch["code"].astype(str).str.zfill(6)
    positions = pd.read_csv(ROOT / "state/positions.csv", dtype={"code": str})
    positions["code"] = positions["code"].fillna("").str.zfill(6)
    held = positions[positions["code"].str.fullmatch(r"\d{6}")].set_index("code")

    market = mc.build(END, ["宽基", "中证行业", "主题"], with_pool=True)
    index_by_symbol = {x["symbol"]: x for x in market["indices"] if "error" not in x}
    rows = []
    for _, w in watch.iterrows():
        code, name = w["code"], w["name"]
        lv = t0_orders.levels(code, END)
        daily = t0_forecast.load_daily(code)
        hist = daily[daily["date"] < TRADE_DATE]
        last_ret = float(hist.iloc[-1]["ret"])
        fc = t0_forecast.next_gap_profile(hist, last_ret)
        sector = mc.POOL_SECTOR[code]
        is_held = code in held.index
        shares = int(held.at[code, "shares"]) if is_held else 0
        cost = float(held.at[code, "avg_cost"]) if is_held else None
        c_upper_pct = -1.5 if code == "002156" else -1.25
        b_min = B_MIN[code]
        open_px = OPENING_0925[code]
        gap_pct = round((open_px / lv["prev_close"] - 1) * 100, 2)
        if code == "600988":
            opening_action = "机构派发后连续走弱，继续回避"
        elif not is_held:
            opening_action = "平开A空间达标但无底仓，只观察" if lv["space_atr"] >= 0.5 else "无底仓且空间不足，不做"
        elif abs(gap_pct) < 0.5 and lv["space_atr"] < 0.5:
            opening_action = "平开且空间不足，不做"
        else:
            opening_action = "按缺口与盘中确认条件执行"
        row = {
            "code": code, "name": name, "held": is_held,
            "open_0925": open_px, "opening_gap_pct": gap_pct, "opening_action": opening_action,
            "t0_shares": int(shares / 300) * 100 if is_held else 0,
            "avg_cost": cost, "protect_10pct": round(cost * 0.9, 2) if cost else None,
            "prev_close": lv["prev_close"], "yesterday_pct": round(last_ret, 2),
            "atr": lv["atr"], "atr_pct": lv["atr_pct"],
            "support": lv["sup"], "resistance": lv["res"],
            "flat_buy": lv["buy"], "flat_sell": lv["sell"],
            "flat_space_atr": lv["space_atr"], "flat_ok": lv["space_atr"] >= 0.5,
            "c_open_low": round(lv["prev_close"] * 0.97, 2),
            "c_open_high": round(lv["prev_close"] * (1 + c_upper_pct / 100), 2),
            "c_target": lv["target_c"], "b_cover": lv["cover_px"],
            "b_open_low": round(lv["prev_close"] * (1 + b_min / 100), 2) if b_min else None,
            "b_open_high": round(lv["prev_close"] * 1.025, 2) if b_min else None,
            "sector": sector,
            "sector_ret1": index_by_symbol.get(sector, {}).get("ret1_pct"),
            "sector_mom5": index_by_symbol.get(sector, {}).get("mom5_pct"),
            "gap_up12_prob": fc.get("p_gap_up12"),
            "gap_down125_prob": fc.get("p_gap_down125"),
            "forecast_n": fc.get("n"),
        }
        rows.append(row)

    df = pd.DataFrame(rows)
    df.to_csv(OUT / f"premarket_{TRADE_DATE}.csv", index=False, encoding="utf-8-sig")
    pos = [{
        "code": code, "name": r["name"], "shares": int(r["shares"]),
        "avg_cost": float(r["avg_cost"]), "prev_close": float(r["last_price"]),
        "t0_shares": int(int(r["shares"]) / 300) * 100,
        "protect_10pct": round(float(r["avg_cost"]) * 0.9, 2),
    } for code, r in held.iterrows()]
    result = {
        "meta": {"trade_date": TRADE_DATE, "data_end": END,
                 "fee_pct": 0.112, "slippage": False, "max_orders": 2,
                 "opening_snapshot_time": "2026-12-23 09:25",
                 "index_open_0925": INDEX_OPEN_0925,
                 "quote_note": "交易价位以 2026-12-22 收盘计算；开盘分档使用腾讯 09:25 集合竞价快照"},
        "market": market, "positions": pos, "watchlist": rows,
        "announcements": {"2026-12-22": "000969 部分限制性股票回购注销完成",
                          "2026-12-23": "截至盘前检索，13 只无新增公告"},
    }
    (OUT / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    cols = ["code", "name", "prev_close", "open_0925", "opening_gap_pct", "opening_action",
            "yesterday_pct", "atr", "flat_space_atr", "c_open_low", "c_open_high",
            "c_target", "b_open_low", "b_open_high", "b_cover",
            "gap_up12_prob", "gap_down125_prob"]
    print(df[df["held"]][cols].to_string(index=False))
    print(f"\n输出: {OUT / 'results.json'}")


if __name__ == "__main__":
    main()
