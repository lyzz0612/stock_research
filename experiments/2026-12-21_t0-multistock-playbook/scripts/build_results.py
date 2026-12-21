# -*- coding: utf-8 -*-
"""把 summary.json + all_days.csv 精简成本实验的 results.json。入库以支持离线复现。

运行（仓库根目录）: .venv/bin/python experiments/2026-12-21_t0-multistock-playbook/scripts/build_results.py
"""
import json
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
           if (p / "scripts").is_dir() and (p / "experiments").is_dir())
EXP = ROOT / "experiments/2026-12-21_t0-multistock-playbook"
S = json.loads((EXP / "summary.json").read_text(encoding="utf-8"))
df = pd.read_csv(EXP / "all_days.csv", dtype={"code": str})
f5 = df[df.date.between("2026-12-15", "2026-12-21")]

FINAL = "b1000A(高开未破改区间)"
BASE = "routed(基准分流)"


def blk(d, ret, fill):
    r = d[ret].astype(float)
    f = r[d[fill].astype(bool)]
    return {"days": int(len(r)), "trades": int(len(f)),
            "win_rate_pct": round(float((f > 0).mean() * 100), 1) if len(f) else None,
            "mean_trade_pct": round(float(f.mean()), 2) if len(f) else None,
            "sum_pct": round(float(r.sum()), 1), "worst_pct": round(float(r.min()), 2),
            "best_pct": round(float(r.max()), 2)}


cols = {FINAL: ("ret_b1000a", "fill_b1000a"), BASE: ("ret_routed", "fill_routed2"),
        "A_区间正T": ("ret_A", "fill_A"), "B_高开反T": ("ret_B", "fill_B"),
        "C_低开修复": ("ret_C", "fill_C"), "D_VWAP偏离": ("ret_D", "fill_D")}

out = {
    "experiment": "2026-12-21_t0-multistock-playbook",
    "universe": "state/t0_focus_watchlist.csv 13 只主板重点股（顺序即优先级）",
    "data": {"daily": "data/a_<symbol>_daily_qfq_2025-09-01_2026-12-21.csv（13 份，前复权）",
             "intraday_5m": "新浪 CN_MarketDataService.getKLineData，scale=5，约 21 个交易日；快照见 per_stock/<code>/m5.csv",
             "sample": "2026-11-21 ~ 2026-12-21（21 个交易日 × 13 只 = 273 个股票日）",
             "focus_window": "2026-12-15 ~ 2026-12-21（5 个交易日 × 13 只 = 65 个股票日）"},
    "params_final": {"gap_up": 0.005, "gap_down": -0.005, "stop_atr": 0.35,
                     "target_atr_fix": 0.6, "short_stop_pct": 0.01,
                     "short_entry": "10:00 收盘仍低于开盘价才卖（确认回落）",
                     "short_else": "10:00 仍在开盘价上方 -> 不反T，改挂区间正T（支撑买/阻力卖）",
                     "round_step": 0.5, "tick": 0.01, "fee_per_trade_pct": 0.12},
    "pooled_21d": {k: blk(df, *v) for k, v in cols.items()},
    "pooled_5d": {k: blk(f5, *v) for k, v in cols.items()},
    "final_by_day_type": S["scenarios"]["final"]["by_day_type"][FINAL],
    "final_by_stock": S["scenarios"]["final"]["by_stock"][FINAL],
    "baseline_by_stock": S["scenarios"]["final"]["by_stock"][BASE],
    "sensitivity": {tag: {"routed_sum_pct": sc["pooled"][BASE]["sum_pct"],
                          "final_sum_pct": sc["pooled"][FINAL]["sum_pct"],
                          "final_win_rate_pct": sc["pooled"][FINAL]["win_rate_pct"],
                          "final_worst_pct": sc["pooled"][FINAL]["worst_pct"],
                          "params": sc["params"]}
                    for tag, sc in S["scenarios"].items()},
    "rejected_variants": {
        "aspace(目标空间<0.4ATR顺延)": S["scenarios"]["aspace0.4"]["pooled"][FINAL],
        "cvwap(C需站上VWAP)": S["scenarios"]["final"]["pooled"]["cvwap(C需站上VWAP)"],
        "dual(低开A/C双档)": S["scenarios"]["final"]["pooled"]["dual(低开A/C双档)"],
        "strict(B+C双确认)": S["scenarios"]["final"]["pooled"]["strict(B+C双确认)"],
        "bconf2(反T两根确认)": S["scenarios"]["bconf2"]["pooled"][BASE],
        "bstop0.5(反T窄止损)": S["scenarios"]["bstop0.5"]["pooled"][FINAL],
    },
    "net_of_fee": {"final": {"trades": blk(df, *cols[FINAL])["trades"],
                             "net_sum_pct": round(blk(df, *cols[FINAL])["sum_pct"] - 0.12 * blk(df, *cols[FINAL])["trades"], 1)},
                   "baseline": {"trades": blk(df, *cols[BASE])["trades"],
                                "net_sum_pct": round(blk(df, *cols[BASE])["sum_pct"] - 0.12 * blk(df, *cols[BASE])["trades"], 1)}},
    "caveats": "限价单按“价格触及即成交”理想化处理；未计滑点与排队；反T 需底仓；21 日单窗口、13 只样本，"
               "累计为等量仓位单利相加，不是年化，也不是组合实盘收益。",
}
(EXP / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("wrote results.json")
print(json.dumps(out["pooled_21d"], ensure_ascii=False, indent=1)[:800])
