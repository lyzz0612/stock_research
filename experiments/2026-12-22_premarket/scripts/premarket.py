# -*- coding: utf-8 -*-
"""12-22 盘前：13 只重点股档位 + 今日动作预案（按 v3 定稿规则）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "experiments/2026-12-22_premarket"

# 单票标定：b_gap=反T 最小缺口(%)、b_cap=反T 最大缺口(%)、c_deep=低开可做的最深档、c_shallow=浅缺口是否做
CFG = {
    "603799": dict(b_gap=1.2, b_cap=2.5, c_shallow=True, note="华友钴业"),
    "601168": dict(b_gap=1.2, b_cap=None, c_shallow=True, note="西部矿业"),
    "000960": dict(b_gap=1.2, b_cap=None, c_shallow=False, note="锡业股份"),
    "000969": dict(b_gap=1.0, b_cap=None, c_shallow=False, note="安泰科技（低开不做）"),
    "002156": dict(b_gap=1.2, b_cap=None, c_shallow=True, note="通富微电"),
    "002241": dict(b_gap=1.0, b_cap=None, c_shallow=False, note="歌尔股份"),
    "002517": dict(b_gap=1.2, b_cap=None, c_shallow=False, note="恺英网络"),
    "002532": dict(b_gap=1.2, b_cap=2.5, c_shallow=False, note="天山铝业"),
    "002558": dict(b_gap=0.8, b_cap=None, c_shallow=False, note="巨人网络（半仓）"),
    "600563": dict(b_gap=1.2, b_cap=None, c_shallow=True, note="法拉电子（|缺口|<0.9% 不做）"),
    "600711": dict(b_gap=1.2, b_cap=2.5, c_shallow=True, note="盛屯矿业"),
    "600988": dict(b_gap=1.2, b_cap=None, c_shallow=False, note="赤峰黄金（半仓）"),
    "601233": dict(b_gap=None, b_cap=None, c_shallow=True, note="桐昆股份（只做低开）"),
}
SECTOR = {"603799": "sh000819", "601168": "sh000819", "000960": "sh000819", "000969": "sh000988",
          "002156": "sh000993", "002241": "sh000993", "002517": "sh000993", "002532": "sh000819",
          "002558": "sh000993", "600563": "sh000993", "600711": "sh000819", "600988": "sh000819",
          "601233": "sh000819"}


def load_daily(code: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_*{code}_daily_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d = d.sort_values("date").reset_index(drop=True)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - d["close"].shift()).abs(),
                    (d["low"] - d["close"].shift()).abs()], axis=1).max(axis=1)
    d["atr14"] = tr.rolling(14).mean()
    d["ma20"] = d["close"].rolling(20).mean()
    d["ret1"] = d["close"].pct_change() * 100
    d["vol_ratio"] = d["volume"] / d["volume"].rolling(5).mean().shift()
    return d


def idx_state(sym: str) -> dict:
    f = sorted(ROOT.glob(f"data/a_{sym}_index_daily_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d = d.sort_values("date").reset_index(drop=True)
    d["ret1"] = d["close"].pct_change() * 100
    d["ma20"] = d["close"].rolling(20).mean()
    last = d.iloc[-1]
    return {"date": last["date"], "close": float(last["close"]), "ret1": float(last["ret1"]),
            "ret5": float(d["close"].pct_change(5).iloc[-1] * 100),
            "vs_ma20": float((last["close"] / last["ma20"] - 1) * 100)}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    wl = pd.read_csv(ROOT / "state/t0_focus_watchlist.csv", encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    mkt = idx_state("sh000001")
    sectors = {k: idx_state(k) for k in ("sh000819", "sh000993", "sh000988")}
    rows = []
    for _, r in wl.iterrows():
        code = r["code"]
        d = load_daily(code)
        last, prev = d.iloc[-1], d.iloc[-2]
        pc, atr = float(last["close"]), float(last["atr14"])
        piv_s1 = 2 * pc - float(last["high"])
        piv_r1 = 2 * pc - float(last["low"])
        sup = max(float(last["low"]), round(piv_s1, 2))
        res = min(float(last["high"]), round(piv_r1, 2))
        cfg = CFG[code]
        sec = sectors[SECTOR[code]]
        gap_up = round(pc * (1 + (cfg["b_gap"] or 99) / 100), 2)
        gap_dn = round(pc * (1 - 0.005), 2)
        rows.append({
            "code": code, "name": r["name"], "prev_close": round(pc, 2),
            "yesterday_pct": round(float(last["ret1"]), 2),
            "atr14": round(atr, 2), "atr_pct": round(atr / pc * 100, 2),
            "amplitude_pct": round((float(last["high"]) - float(last["low"])) / pc * 100, 2),
            "vol_ratio": round(float(last["vol_ratio"]), 2) if pd.notna(last["vol_ratio"]) else None,
            "vs_ma20_pct": round((pc / float(last["ma20"]) - 1) * 100, 2),
            "support": sup, "resistance": res,
            "range_atr": round((res - sup) / atr, 2),
            "b_trigger": gap_up if cfg["b_gap"] else None,
            "b_cap": round(pc * (1 + cfg["b_cap"] / 100), 2) if cfg["b_cap"] else None,
            "b_stop_pct": 3.0, "b_cover": round(sup, 2),
            "c_shallow_ok": cfg["c_shallow"], "c_target": round(pc + 0.6 * atr, 2),
            "c_stop": round(pc * 0.99, 2),
            "sector": SECTOR[code], "sector_ret1": round(sec["ret1"], 2),
            "note": cfg["note"],
        })
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "premarket_2026-12-22.csv", index=False, encoding="utf-8-sig")
    print("== 市场 ==")
    print(f"上证 {mkt['date']} 收 {mkt['close']:.2f}（{mkt['ret1']:+.2f}%，5日 {mkt['ret5']:+.2f}%，"
          f"距20日线 {mkt['vs_ma20']:+.2f}%）")
    for k, v in sectors.items():
        print(f"{k} 收 {v['close']:.2f}（{v['ret1']:+.2f}%，5日 {v['ret5']:+.2f}%，距20日线 {v['vs_ma20']:+.2f}%）")
    print("\n== 13 只档位 ==")
    pd.set_option("display.width", 200)
    print(df[["code", "name", "prev_close", "yesterday_pct", "atr14", "atr_pct", "amplitude_pct",
              "vol_ratio", "vs_ma20_pct", "support", "resistance", "range_atr",
              "b_trigger", "b_cap", "c_target", "c_stop", "c_shallow_ok"]].to_string(index=False))


if __name__ == "__main__":
    main()
