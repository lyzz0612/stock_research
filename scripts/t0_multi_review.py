# -*- coding: utf-8 -*-
"""多股票（T0 重点关注名单）分时复盘：跨票汇总 + 规则修正 + 参数敏感性。

前置：目标股票已有日线缓存（scripts/fetch.py daily <code> --start ... --end ... --adjust qfq）。
5 分钟线首次运行时从新浪拉取并落盘到 <out-dir>/per_stock/<code>/m5.csv，之后复用。

用法（仓库根目录）:
  .venv/bin/python scripts/t0_multi_review.py --end 2026-12-21 --out-dir experiments/xxx
  .venv/bin/python scripts/t0_multi_review.py --codes 603799,601168 --end 2026-12-21 --out-dir experiments/xxx

输出:
  <out-dir>/all_days.csv          逐票逐日明细（四套规则收益 + 分时确认信息）
  <out-dir>/scenario_summary.csv  各参数场景 × 规则 的成交/胜率/均值/累计/最差单日
  <out-dir>/summary.json          完整汇总（含按日型、按股票、修正规则对照）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import _common as common
import t0_intraday_review as tt

WATCHLIST = common.ROOT / "state" / "t0_focus_watchlist.csv"
COLS = ["A_区间正T", "B_高开反T", "C_低开修复", "D_VWAP偏离"]

# 参数场景：final 为定稿口径，其余为单变量扰动（缺口阈值 / 止损 / 目标 / 确认 / 反T止损）
SCENARIOS = [
    {"tag": "final", "gap": 0.005, "stop": 0.35, "target": 0.6},
    {"tag": "target0.5(旧口径)", "gap": 0.005, "stop": 0.35, "target": 0.5},
    {"tag": "gap0.3", "gap": 0.003, "stop": 0.35, "target": 0.6},
    {"tag": "gap0.4", "gap": 0.004, "stop": 0.35, "target": 0.6},
    {"tag": "gap0.8", "gap": 0.008, "stop": 0.35, "target": 0.6},
    {"tag": "stop0.25", "gap": 0.005, "stop": 0.25, "target": 0.6},
    {"tag": "stop0.30", "gap": 0.005, "stop": 0.30, "target": 0.6},
    {"tag": "stop0.45", "gap": 0.005, "stop": 0.45, "target": 0.6},
    {"tag": "stop0.50", "gap": 0.005, "stop": 0.50, "target": 0.6},
    {"tag": "target0.4", "gap": 0.005, "stop": 0.35, "target": 0.4},
    {"tag": "target0.7", "gap": 0.005, "stop": 0.35, "target": 0.7},
    {"tag": "target0.8", "gap": 0.005, "stop": 0.35, "target": 0.8},
    {"tag": "aspace0.4", "gap": 0.005, "stop": 0.35, "target": 0.6, "aspace": 0.4},
    {"tag": "bconf2", "gap": 0.005, "stop": 0.35, "target": 0.6, "bconf": 2},
    {"tag": "bstop0.5", "gap": 0.005, "stop": 0.35, "target": 0.6, "bstop": 0.005},
    {"tag": "bstop1.5", "gap": 0.005, "stop": 0.35, "target": 0.6, "bstop": 0.015},
    {"tag": "bstop2.0", "gap": 0.005, "stop": 0.35, "target": 0.6, "bstop": 0.02},
]


def load_watchlist(codes: str = "") -> pd.DataFrame:
    wl = pd.read_csv(WATCHLIST, encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    if codes:
        want = [c.strip().zfill(6) for c in codes.split(",") if c.strip()]
        wl = wl[wl["code"].isin(want)].copy()
        wl["_o"] = wl["code"].map({c: i for i, c in enumerate(want)})
        wl = wl.sort_values("_o").drop(columns="_o")
    return wl.reset_index(drop=True)


def ensure_m5(code: str, out_dir: Path) -> Path:
    path = out_dir / "per_stock" / code / "m5.csv"
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    df = tt.fetch_intraday(common.normalize_symbol(code), 5)
    df.to_csv(path, index=False, encoding="utf-8")
    return path


def vwap_ok(m5: pd.DataFrame, date: str, hm: str) -> bool | None:
    """入场当根 5 分钟 K 线收盘价是否站上当日 VWAP。"""
    d = m5[m5["date"] == date]
    if d.empty or not hm:
        return None
    d = tt.with_vwap(d)
    bar = d[d["hm"] == hm]
    if bar.empty:
        return None
    return bool(float(bar["close"].iloc[0]) >= float(bar["vwap"].iloc[0]))


def sim_short_1000(d: pd.DataFrame, open_px: float, cover_px: float, stop_pct: float = 0.01) -> dict:
    """10:00 确认反T：10:00 收盘仍低于开盘价才卖出（卖价=该根收盘），回补支撑/止损/尾盘。"""
    out = {"filled": False, "entry": None, "ret_pct": 0.0, "entry_time": None, "exit": None}
    bars = d.index[d["hm"] <= "10:00"]
    if not len(bars):
        return out
    i0 = int(bars[-1])
    entry = float(d["close"].iloc[i0])
    if entry >= open_px:
        return out
    out.update({"filled": True, "entry": round(entry, 2), "entry_time": d["hm"].iloc[i0],
                "stop": round(entry * (1 + stop_pct), 2)})
    for i in range(i0 + 1, len(d)):
        row = d.iloc[i]
        if row["high"] >= out["stop"]:
            out["exit"] = {"price": round(max(out["stop"], float(row["open"])), 2),
                           "time": row["hm"], "reason": "止损"}
            break
        if row["low"] <= cover_px:
            out["exit"] = {"price": round(min(cover_px, float(row["open"])), 2),
                           "time": row["hm"], "reason": "回补"}
            break
    if out["exit"] is None:
        out["exit"] = {"price": round(float(d["close"].iloc[-1]), 2), "time": d["hm"].iloc[-1], "reason": "尾盘回补"}
    out["ret_pct"] = round((out["entry"] / out["exit"]["price"] - 1) * 100, 2)
    return out


def run_scenario(wl: pd.DataFrame, out_dir: Path, end: str, sample_days: int, sc: dict) -> pd.DataFrame:
    tt.STOP_ATR, tt.TARGET_ATR = sc["stop"], sc["target"]
    tt.GAP_UP, tt.GAP_DOWN = sc["gap"], -sc["gap"]
    tt.A_MIN_SPACE_ATR = sc.get("aspace", 0.0)
    tt.B_CONFIRM_BARS = sc.get("bconf", 1)
    tt.B_STOP_PCT = sc.get("bstop", 0.01)
    rows = []
    for _, s in wl.iterrows():
        code, name = s["code"], s["name"]
        m5_path = ensure_m5(code, out_dir)
        m5 = pd.read_csv(m5_path)
        m5["date"] = m5["date"].astype(str)
        res = tt.review(code, end, sample_days, 5, str(m5_path))
        for r in res["records"]:
            i, st = r["intraday"], r["strategies"]
            p, b, c = r["pre_open"], st["B_高开反T"], st["C_低开修复"]
            d_bars = m5[m5["date"] == r["date"]]
            m1000 = d_bars[d_bars["hm"] <= "10:00"]
            c1000 = float(m1000["close"].iloc[-1]) if len(m1000) else np.nan
            b3 = (sim_short_1000(d_bars.reset_index(drop=True), i["open"], p["support_px"] + 0.02,
                                 stop_pct=tt.B_STOP_PCT)
                  if i["gap_pct"] >= sc["gap"] * 100 else
                  {"filled": False, "ret_pct": 0.0, "entry_time": None})
            rows.append({
                "code": code, "name": name, "date": r["date"], "day_type": i["day_type"],
                "gap_pct": i["gap_pct"], "amplitude_pct": i["amplitude_pct"],
                "open": i["open"], "high": i["high"], "low": i["low"], "close": i["close"],
                "low_time": i["low_time"], "high_time": i["high_time"],
                "prev_close": p["prev_close"], "atr14": p["atr14"],
                "sup_px": p["support_px"], "res_px": p["resistance_px"],
                "buy_px": st["A_区间正T"].get("buy_px"), "sell_px": st["A_区间正T"].get("sell_px"),
                "atr_pct": round(p["atr14"] / p["prev_close"] * 100, 2),
                "ret_A": st["A_区间正T"]["ret_pct"], "fill_A": st["A_区间正T"]["filled"],
                "ret_B": b["ret_pct"], "fill_B": b["filled"], "b_entry_time": b.get("entry_time"),
                "ret_B3": b3["ret_pct"], "fill_B3": b3["filled"], "b3_entry_time": b3.get("entry_time"),
                "ret_C": c["ret_pct"], "fill_C": c["filled"], "c_entry_time": c.get("entry_time"),
                "ret_D": st["D_VWAP偏离"]["ret_pct"], "fill_D": st["D_VWAP偏离"]["filled"],
                "routed": r["routed"], "ret_routed": r["routed_ret_pct"],
                "c_vwap_ok": vwap_ok(m5, r["date"], c.get("entry_time")) if c["filled"] else None,
                "c1000_vs_open": round((c1000 / i["open"] - 1) * 100, 2) if c1000 == c1000 else None,
                "best_long": r["best"]["long"]["ret_pct"], "best_short": r["best"]["short"]["ret_pct"],
            })
    df = pd.DataFrame(rows)
    df["scenario"] = sc["tag"]
    return df


def variant_cols(df: pd.DataFrame) -> pd.DataFrame:
    """修正规则列：在基准分流上叠加确认条件 / 双档低开。"""
    d = df.copy()
    b_ok = d["fill_B"] & (d["b_entry_time"].fillna("23:59") <= "10:00")
    c_ok = d["fill_C"] & d["c_vwap_ok"].fillna(False).astype(bool)
    gap = d["gap_pct"]
    a, b, c = d["ret_A"].astype(float), d["ret_B"].astype(float), d["ret_C"].astype(float)
    fa, fb, fc = d["fill_A"], d["fill_B"], d["fill_C"]
    up, down = gap >= 0.5, gap <= -0.5

    d["ret_routed2"] = np.where(up, b, np.where(down, c, a))
    d["fill_routed2"] = np.where(up, fb, np.where(down, fc, fa))
    d["ret_bdeadline"] = np.where(up, np.where(b_ok, b, 0.0), np.where(down, c, a))
    d["fill_bdeadline"] = np.where(up, b_ok, np.where(down, fc, fa))
    d["ret_cvwap"] = np.where(up, b, np.where(down, np.where(c_ok, c, 0.0), a))
    d["fill_cvwap"] = np.where(up, fb, np.where(down, c_ok, fa))
    d["ret_strict"] = np.where(up, np.where(b_ok, b, 0.0), np.where(down, np.where(c_ok, c, 0.0), a))
    d["fill_strict"] = np.where(up, b_ok, np.where(down, c_ok, fa))
    # 双档低开：低开日 50% 仓位低开修复 + 50% 仓位区间正T（未成交的一半记 0）
    d["ret_dual"] = np.where(up, b, np.where(down, 0.5 * c + 0.5 * a, a))
    d["fill_dual"] = np.where(up, fb, np.where(down, fa | fc, fa))
    # 10:00 确认反T 替代“首根跌破即卖”
    d["ret_b1000"] = np.where(up, d["ret_B3"].astype(float), np.where(down, c, a))
    d["fill_b1000"] = np.where(up, d["fill_B3"].fillna(False), np.where(down, fc, fa))
    # 高开日再分层：10:00 仍在开盘价上方 -> 不当反T做，改挂区间正T（低吸不追）
    stay_up = up & (d["c1000_vs_open"].fillna(0) >= 0)
    d["ret_b1000a"] = np.where(stay_up, a, np.where(up, d["ret_B3"].astype(float), np.where(down, c, a)))
    d["fill_b1000a"] = np.where(stay_up, fa, np.where(up, d["fill_B3"].fillna(False), np.where(down, fc, fa)))
    d["ret_Aonly"] = a
    d["fill_Aonly"] = fa
    return d


VARIANTS = {
    "routed(基准分流)": ("ret_routed", "fill_routed2"),
    "Aonly(只做区间)": ("ret_Aonly", "fill_Aonly"),
    "bdeadline(B限10:00前破开盘)": ("ret_bdeadline", "fill_bdeadline"),
    "b1000(10:00确认反T)": ("ret_b1000", "fill_b1000"),
    "b1000A(高开未破改区间)": ("ret_b1000a", "fill_b1000a"),
    "cvwap(C需站上VWAP)": ("ret_cvwap", "fill_cvwap"),
    "strict(B+C双确认)": ("ret_strict", "fill_strict"),
    "dual(低开A/C双档)": ("ret_dual", "fill_dual"),
}


def stats(df: pd.DataFrame, ret_col: str, fill_col: str | None) -> dict:
    """按「每日最多 1 笔、等量仓位」口径统计；fill_col 为空时视为每日都成交。"""
    ret = df[ret_col].astype(float)
    mask = df[fill_col].fillna(False).astype(bool) if fill_col else ret.notna()
    filled = ret[mask]
    return {"days": int(len(ret)), "trades": int(len(filled)),
            "win_rate_pct": round(float((filled > 0).mean() * 100), 1) if len(filled) else None,
            "mean_trade_pct": round(float(filled.mean()), 2) if len(filled) else None,
            "sum_pct": round(float(ret.sum()), 2),
            "worst_pct": round(float(ret.min()), 2), "best_pct": round(float(ret.max()), 2)}


def summarize(df: pd.DataFrame) -> dict:
    out = {"pooled": {}, "by_day_type": {}, "by_stock": {}}
    for rule, col, fcol in [("A_区间正T", "ret_A", "fill_A"), ("B_高开反T", "ret_B", "fill_B"),
                            ("C_低开修复", "ret_C", "fill_C"), ("D_VWAP偏离", "ret_D", "fill_D"),
                            *[(k, c, f) for k, (c, f) in VARIANTS.items()]]:
        out["pooled"][rule] = stats(df, col, fcol)
    for rule, (col, fcol) in VARIANTS.items():
        grp = {}
        for t, sub in df.groupby("day_type"):
            grp[t] = stats(sub, col, fcol)
        out["by_day_type"][rule] = grp
    for rule, (col, fcol) in VARIANTS.items():
        grp = {}
        for (code, name), sub in df.groupby(["code", "name"]):
            grp[f"{code} {name}"] = stats(sub, col, fcol)
        out["by_stock"][rule] = grp
    out["by_stock"]["A_区间正T"] = {f"{c} {n}": stats(s, "ret_A", "fill_A")
                                    for (c, n), s in df.groupby(["code", "name"])}
    return out


def main(argv=None) -> None:
    common.init_console()
    p = argparse.ArgumentParser(description="多股票 T0 分时复盘汇总", formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=__doc__)
    p.add_argument("--codes", default="", help="逗号分隔，默认读 state/t0_focus_watchlist.csv")
    p.add_argument("--end", default="2026-12-21")
    p.add_argument("--sample-days", type=int, default=21)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--skip-sensitivity", action="store_true")
    args = p.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wl = load_watchlist(args.codes)
    print(f"股票池 {len(wl)} 只：{', '.join(wl['code'] + wl['name'])}")

    scenarios = SCENARIOS[:1] if args.skip_sensitivity else SCENARIOS
    frames, summary = {}, {"end": args.end, "sample_days": args.sample_days,
                           "codes": wl["code"].tolist(), "scenarios": {}}
    for sc in scenarios:
        df = variant_cols(run_scenario(wl, out_dir, args.end, args.sample_days, sc))
        frames[sc["tag"]] = df
        summary["scenarios"][sc["tag"]] = {"params": sc, **summarize(df)}
        print(f"[{sc['tag']}] 完成：{len(df)} 个股票日")

    primary = scenarios[0]["tag"]
    frames[primary].drop(columns=["scenario"]).to_csv(out_dir / "all_days.csv", index=False, encoding="utf-8")

    rows = []
    for tag, df in frames.items():
        s = summary["scenarios"][tag]
        for rule, v in s["pooled"].items():
            rows.append({"scenario": tag, "rule": rule, **v})
    pd.DataFrame(rows).to_csv(out_dir / "scenario_summary.csv", index=False, encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n",
                                          encoding="utf-8")

    print(f"\n=== 定稿场景 [{primary}]：跨票汇总（13 只 × {args.sample_days} 日）===")
    for rule, v in summary["scenarios"][primary]["pooled"].items():
        print(f"{rule:24s} 成交 {v['trades']:3d}/{v['days']}  胜率 {str(v['win_rate_pct']):>5s}%  "
              f"单笔 {str(v['mean_trade_pct']):>6s}%  累计 {v['sum_pct']:>7.2f}%  最差 {v['worst_pct']:>6.2f}%")

    print("\n=== 定稿场景：按日型（平均单笔 % / 累计 %）===")
    for rule in ("routed(基准分流)", "b1000A(高开未破改区间)", "A_区间正T"):
        print(f"-- {rule}")
        if rule in summary["scenarios"][primary]["by_day_type"]:
            for t, v in summary["scenarios"][primary]["by_day_type"][rule].items():
                print(f"   {t:6s} 天数 {v['days']:3d} 成交 {v['trades']:3d} 均值 {v['mean_trade_pct']} 累计 {v['sum_pct']}")

    print("\n=== 参数敏感性（累计 % / 胜率 %）===")
    for tag in frames:
        v1 = summary["scenarios"][tag]["pooled"]["routed(基准分流)"]
        v2 = summary["scenarios"][tag]["pooled"]["b1000A(高开未破改区间)"]
        print(f"{tag:16s} 基准分流 {v1['sum_pct']:>7.2f}%  定稿规则 {v2['sum_pct']:>7.2f}% "
              f"({v2['win_rate_pct']}%/{v2['mean_trade_pct']}%)  最差 {v2['worst_pct']}")

    print(f"\n已写出: {out_dir}/all_days.csv, scenario_summary.csv, summary.json")


if __name__ == "__main__":
    main()
