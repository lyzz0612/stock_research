# -*- coding: utf-8 -*-
"""T0 定稿策略 v2：日线状态 / 基本面特征扫描 + 「允许当日不做」的胜率提升实验。

前置：已有 experiments/2026-12-21_t0-multistock-playbook/ 下的 all_days.csv 与
per_stock/<code>/m5.csv（由 scripts/t0_multi_review.py 生成），以及 13 只日线缓存。

本脚本做四件事（不重跑分时模拟，直接复用上面的产物）：
  1. 用「前一交易日及之前」的日线给每个股票日补状态特征（均线位置、动量、ATR 分位、
     量能比、20 日区间位置、池内宽度等），再用腾讯快照补静态 PE/PB/市值；
  2. 对三个决策人群（低开 C / 平开 A / 高开 B）做单变量分档，看哪个特征能事前区分
     「低开续跌」与「低开修复」、「平开薄利单」与「平开有效单」；
  3. 用 5 分钟线精确重算两条新规则（C 的 10:00 早退、C 的 10:00 确认入场），
     叠加上一步筛出的过滤条件，与 v1 定稿逐项对照；
  4. 输出 feature_scan.csv / variant_summary.csv / all_days_v2.csv / results.json + 图。

用法（仓库根目录）:
  .venv/bin/python scripts/t0_playbook_v2.py \
      --playbook-dir experiments/2026-12-21_t0-multistock-playbook \
      --out-dir experiments/2026-12-21_t0-playbook-v2-winrate
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

import _common as common
import fees
import t0_intraday_review as tt

FEE_PCT = fees.COST_BASE  # 往返成本 0.112%（万3佣金+印花税0.05%+过户费），见 scripts/fees.py
TARGET_ATR = 0.6
STOP_ATR = 0.35
GAP_UP, GAP_DOWN = 0.5, -0.5
TARGET_SCAN = {"t04": 0.4, "t05": 0.5, "t08": 0.8}   # C 目标距离的胜率/累计取舍扫描

# 单变量分档：阈值先验给定（不按结果调），避免用最优切点过拟合
FEATURE_BINS = {
    "gap_pct": [-99, -2.0, -1.0, -0.5, 99],
    "atr_pct": [0, 3.0, 4.0, 5.0, 99],
    "atr_rank60": [0, 33, 66, 101],
    "px_ma20": [-99, -3, 0, 3, 99],
    "px_ma60": [-99, -5, 0, 5, 99],
    "ma20_slope": [-99, -1, 0, 1, 99],
    "dd20": [-99, -8, -4, -1, 99],
    "pos20": [0, 0.3, 0.5, 0.7, 1.01],
    "ret1": [-99, -2, -0.5, 0.5, 2, 99],
    "ret5": [-99, -4, -1, 2, 5, 99],
    "vol_ratio5": [0, 0.8, 1.0, 1.3, 99],
    "rsi14": [0, 40, 50, 60, 101],
    "amp_prev": [0, 2, 3, 4, 99],
    "space_atr": [0, 0.5, 0.8, 1.2, 99],
    "pool_ret1": [-99, -0.5, 0, 0.5, 99],
    "pool_breadth": [0, 40, 60, 101],
}


# ---------------------------------------------------------------- 日线特征

def find_daily(code: str, end: str) -> Path:
    sym = common.normalize_symbol(code)
    best = None
    for path in common.DATA_DIR.glob(f"a_{sym}_daily_qfq_*.csv"):
        m = re.search(r"_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.csv$", path.name)
        if not m or m.group(2) < end:
            continue
        if best is None or m.group(2) > best[0]:
            best = (m.group(2), path)
    if best is None:
        raise FileNotFoundError(f"缺少 {sym} 日线缓存（截止 >= {end}）")
    return best[1]


def _rsi14(close: pd.Series) -> pd.Series:
    diff = close.diff()
    up = diff.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-diff.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def daily_features(code: str, end: str) -> pd.DataFrame:
    """返回以交易日索引的特征表（每行 = 该日收盘后可知的状态）。"""
    df = pd.read_csv(find_daily(code, end))
    df["date"] = df["date"].astype(str).str[:10]
    d = df.sort_values("date").reset_index(drop=True).copy()
    c = d["close"].astype(float)
    prev_c = c.shift(1)
    d["ma5"], d["ma10"] = c.rolling(5).mean(), c.rolling(10).mean()
    d["ma20"], d["ma60"] = c.rolling(20).mean(), c.rolling(60).mean()
    tr = pd.concat([d["high"] - d["low"], (d["high"] - prev_c).abs(), (d["low"] - prev_c).abs()],
                   axis=1).max(axis=1)
    d["atr14"] = tr.rolling(14).mean()
    d["ret1"] = (c / prev_c - 1) * 100
    d["ret5"] = (c / c.shift(5) - 1) * 100
    d["ret10"] = (c / c.shift(10) - 1) * 100
    d["ret20"] = (c / c.shift(20) - 1) * 100
    d["vol_ratio5"] = d["volume"] / d["volume"].rolling(5).mean().shift(1)
    d["high20"], d["low20"] = d["high"].rolling(20).max(), d["low"].rolling(20).min()
    d["amp_prev"] = (d["high"] - d["low"]) / prev_c * 100
    d["px_ma20"] = (c / d["ma20"] - 1) * 100
    d["px_ma60"] = (c / d["ma60"] - 1) * 100
    d["ma20_slope"] = (d["ma20"] / d["ma20"].shift(5) - 1) * 100
    d["dd20"] = (c / d["high20"] - 1) * 100
    d["pos20"] = (c - d["low20"]) / (d["high20"] - d["low20"]).replace(0, np.nan)
    d["rsi14"] = _rsi14(c)
    d["atr_pct"] = d["atr14"] / c * 100
    d["atr_rank60"] = d["atr_pct"].rolling(60).apply(lambda s: float((s.iloc[-1] >= s).mean() * 100), raw=False)
    keep = ["date", "close", "ma20", "ma60", "atr14", "atr_pct", "atr_rank60", "px_ma20", "px_ma60",
            "ma20_slope", "dd20", "pos20", "ret1", "ret5", "ret10", "ret20", "vol_ratio5",
            "rsi14", "amp_prev", "high20", "low20"]
    out = d[keep].copy()
    out["code"] = code
    return out


def attach_features(all_days: pd.DataFrame, end: str) -> pd.DataFrame:
    """把「前一交易日」的状态特征 merge 到逐日明细上（向前取最近一个交易日，无未来函数）。"""
    feats, prev_rows = [], []
    for code, g in all_days.groupby("code"):
        d = daily_features(code, end).sort_values("date").reset_index(drop=True)
        feats.append(d)
        dates = d["date"].tolist()
        for day in g["date"].astype(str):
            i = int(np.searchsorted(dates, day, side="left"))
            prev_rows.append({"code": code, "date": day, "feat_date": dates[i - 1] if i > 0 else None})
    panel = pd.concat(feats, ignore_index=True)
    # 池内状态：全池前一日平均涨跌 + 站上 MA20 的比例（横截面，仍是前一交易日信息）
    pool = panel.groupby("date").agg(pool_ret1=("ret1", "mean"),
                                     pool_breadth=("px_ma20", lambda s: float((s > 0).mean() * 100))).reset_index()
    panel = panel.merge(pool, on="date", how="left")

    key = pd.DataFrame(prev_rows).dropna(subset=["feat_date"])
    merged = all_days.copy()
    merged["date"] = merged["date"].astype(str).str[:10]
    merged = merged.merge(key, on=["code", "date"], how="left")
    keep = [c for c in panel.columns if c not in ("code", "close", "date") and c not in merged.columns]
    pf = panel[["code", "date"] + keep].rename(columns={"date": "feat_date"})
    merged = merged.merge(pf, on=["code", "feat_date"], how="left")
    # 区间空间（盘前就能算）：目标空间 / 支撑距离，都以 ATR 归一
    atr = merged["atr14"].astype(float)
    merged["space_atr"] = (merged["sell_px"] - merged["buy_px"]) / atr
    merged["sup_dist_atr"] = (merged["prev_close"] - merged["buy_px"]) / atr
    merged["gap_atr"] = merged["gap_pct"] / 100 * merged["prev_close"] / atr
    return merged


# ---------------------------------------------------------------- 低开 C 的两种新退出

def sim_c(d: pd.DataFrame, open_px: float, target: float, stop: float, mode: str = "base") -> dict:
    """低开修复正T 的三种口径。

    base  : 09:35 起 5 分钟收盘收回开盘价即按开盘价买，目标/止损/尾盘平（v1 定稿）
    exit10: 同上，但 10:00 若收盘又跌回开盘价下方 -> 按 10:00 收盘价平（小亏替代止损）
    conf10: 不在 10:00 前入场；10:00 收盘 >= 开盘价才按 10:00 收盘价买，否则当日不做
    """
    out = {"filled": False, "entry": None, "ret_pct": 0.0, "entry_time": None, "exit": None}
    for i in range(len(d)):
        row = d.iloc[i]
        if not out["filled"]:
            if mode == "conf10":
                if row["hm"] >= "10:00" and row["close"] >= open_px:
                    out["filled"] = True
                    out["entry"] = round(float(row["close"]), 2)
                    out["entry_time"] = row["hm"]
                elif row["hm"] >= "10:00":
                    return out  # 10:00 仍未收回 -> 当日不做
                continue
            if row["hm"] >= "09:35" and row["close"] >= open_px:
                out["filled"] = True
                out["entry"] = round(open_px, 2)
                out["entry_time"] = row["hm"]
            continue
        if mode == "exit10" and row["hm"] == "10:00" and row["close"] < open_px:
            out["exit"] = {"price": round(float(row["close"]), 2), "time": "10:00", "reason": "10:00回落"}
            break
        if row["low"] <= stop:
            out["exit"] = {"price": round(stop, 2), "time": row["hm"], "reason": "止损"}
            break
        if row["high"] >= target:
            out["exit"] = {"price": round(target, 2), "time": row["hm"], "reason": "目标"}
            break
    if out["filled"] and out["exit"] is None:
        out["exit"] = {"price": round(float(d["close"].iloc[-1]), 2), "time": d["hm"].iloc[-1], "reason": "尾盘平"}
    if out["filled"]:
        out["ret_pct"] = round((out["entry"] and (out["exit"]["price"] / out["entry"] - 1) * 100) or 0.0, 2)
    return out


def recompute_c(df: pd.DataFrame, m5_dir: Path) -> pd.DataFrame:
    """逐行用 5 分钟线重算 C 的 base / exit10 / conf10 三种口径。"""
    rows = []
    cache: dict[str, pd.DataFrame] = {}
    for _, r in df.iterrows():
        code = r["code"]
        if code not in cache:
            m = pd.read_csv(m5_dir / code / "m5.csv")
            m["date"] = m["date"].astype(str)
            cache[code] = m
        d = cache[code]
        d = d[d["date"] == r["date"]].reset_index(drop=True)
        res = {"c_base_ret": np.nan, "c_base_fill": False, "c_exit10_ret": np.nan, "c_exit10_fill": False,
               "c_conf10_ret": np.nan, "c_conf10_fill": False, "c_conf10_entry": None}
        for key in TARGET_SCAN:
            res[f"c_{key}_ret"], res[f"c_{key}_fill"] = np.nan, False
        if len(d) and r["gap_pct"] <= GAP_DOWN:
            open_px = float(d["open"].iloc[0])
            prev_close, atr = float(r["prev_close"]), float(r["atr14"])
            target = round(prev_close + TARGET_ATR * atr, 2)
            first30 = d[d["hm"] <= "10:00"]
            l30 = float(first30["low"].min()) if len(first30) else float(d["low"].min())
            stop = round(l30 - 0.05, 2)
            for mode, key in (("base", "c_base"), ("exit10", "c_exit10"), ("conf10", "c_conf10")):
                if mode == "base":
                    res["c_base_ret"] = float(r["ret_C"])
                    res["c_base_fill"] = bool(r["fill_C"])
                    continue
                s = sim_c(d, open_px, target, stop, mode)
                res[f"{key}_ret"] = s["ret_pct"]
                res[f"{key}_fill"] = s["filled"]
                if mode == "conf10":
                    res["c_conf10_entry"] = s.get("entry_time")
            # C 目标距离扫描（胜率 vs 累计的取舍）
            for key, tgt_atr in TARGET_SCAN.items():
                s = sim_c(d, open_px, round(prev_close + tgt_atr * atr, 2), stop, "base")
                res[f"c_{key}_ret"] = s["ret_pct"]
                res[f"c_{key}_fill"] = s["filled"]
        rows.append(res)
    return pd.concat([df.reset_index(drop=True), pd.DataFrame(rows)], axis=1)


# ---------------------------------------------------------------- 分档扫描

def _bucket(v: float, edges: list[float]) -> str | None:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    for lo, hi in zip(edges[:-1], edges[1:]):
        if lo <= v < hi:
            return f"[{lo:g},{hi:g})"
    return None


def scan(df: pd.DataFrame, feat: str, label: str) -> list[dict]:
    edges = FEATURE_BINS[feat]
    rows = []
    for b, sub in df.assign(_b=df[feat].map(lambda v: _bucket(v, edges))).dropna(subset=["_b"]).groupby("_b"):
        fill = sub["_fill"].astype(bool)
        ret = sub["_ret"].astype(float)[fill]
        rows.append({
            "population": label, "feature": feat, "bucket": b, "days": int(len(sub)),
            "trades": int(len(ret)),
            "win_rate_pct": round(float((ret > 0).mean() * 100), 1) if len(ret) else None,
            "mean_trade_pct": round(float(ret.mean()), 2) if len(ret) else None,
            "sum_pct": round(float(sub["_ret"].sum()), 2),
        })
    return rows


# ---------------------------------------------------------------- 变体组合

def compose(df: pd.DataFrame, c_mode: str = "base", low_keep: str = "all",
            flat_keep: str = "all", upa_keep: str = "all", b_keep: str = "all") -> tuple[pd.Series, pd.Series]:
    """按日型组合收益；三个 keep 为「允许不做」的事前过滤条件名。"""
    gap = df["gap_pct"]
    up, down = gap >= GAP_UP, gap <= GAP_DOWN
    stay_up = up & (df["c1000_vs_open"].fillna(0) >= 0)

    ret = pd.Series(0.0, index=df.index)
    fill = pd.Series(False, index=df.index)

    # 高开：10:00 仍站在开盘价上方 -> 区间正T（可用 space 门槛跳过）；否则 10:00 确认反T
    a_up = stay_up & long_ok(df, upa_keep)
    ret = ret.where(~a_up, df["ret_A"].astype(float))
    fill = fill.where(~a_up, df["fill_A"].astype(bool))
    b_mask = up & ~stay_up & short_ok(df, b_keep)
    ret = ret.where(~b_mask, df["ret_B3"].astype(float))
    fill = fill.where(~b_mask, df["fill_B3"].fillna(False).astype(bool))

    # 低开：C 的三种口径 + 可选的事前过滤
    c_ret, c_fill = f"c_{c_mode}_ret", f"c_{c_mode}_fill"
    d_mask = down & low_ok(df, low_keep)
    ret = ret.where(~d_mask, df[c_ret].astype(float).fillna(0.0))
    fill = fill.where(~d_mask, df[c_fill].fillna(False).astype(bool))

    # 平开：区间正T + 可选跳过
    a_mask = (~up) & (~down) & long_ok(df, flat_keep)
    ret = ret.where(~a_mask, df["ret_A"].astype(float))
    fill = fill.where(~a_mask, df["fill_A"].astype(bool))

    return ret.fillna(0.0), fill.fillna(False).astype(bool)


def low_ok(df: pd.DataFrame, name: str) -> pd.Series:
    if name == "all":
        return pd.Series(True, index=df.index)
    if name == "ma20up":
        return df["px_ma20"] >= 0
    if name == "ma20up_mom5up":
        return (df["px_ma20"] >= 0) & (df["ret5"] >= 0)
    if name == "gap_small":
        return df["gap_pct"] >= -1.5
    if name == "gap_deep":
        return df["gap_pct"] <= -1.0
    if name == "no_panic":
        return ~((df["px_ma20"] < 0) & (df["vol_ratio5"] > 1.2))
    if name == "trend_ok":
        return (df["px_ma20"] >= 0) & (df["ma20_slope"] >= 0)
    if name == "pool_nomild":
        return ~((df["pool_ret1"] > -0.5) & (df["pool_ret1"] < 0))
    raise ValueError(name)


def short_ok(df: pd.DataFrame, name: str) -> pd.Series:
    """高开反T 的事前过滤（与低开同名的条件不适用时返回全 True）。"""
    if name == "nofade":
        return df["ret1"] > -2.0
    return pd.Series(True, index=df.index)


def long_ok(df: pd.DataFrame, name: str) -> pd.Series:
    """区间正T（平开日 / 高开续涨日）的事前过滤：目标空间以 ATR 归一。"""
    if name == "all":
        return pd.Series(True, index=df.index)
    if isinstance(name, (int, float)):
        return df["space_atr"] >= float(name)
    if name.startswith("space"):
        return df["space_atr"] >= float(name.replace("space", ""))
    if name == "amp3":
        return df["amp_prev"] >= 3.0
    if name == "atr3.5":
        return df["atr_pct"] >= 3.5
    raise ValueError(name)


def stats(ret: pd.Series, fill: pd.Series, date: pd.Series, days: int, stocks: int = 13) -> dict:
    r = ret[fill]
    daily = ret.groupby(date).sum()
    return {
        "stocks": int(stocks),
        "trades": int(fill.sum()), "days": int(days),
        "skip_days": int(days - fill.sum()),
        "win_rate_pct": round(float((r > 0).mean() * 100), 1) if len(r) else None,
        "net_win_rate_pct": round(float((r > FEE_PCT).mean() * 100), 1) if len(r) else None,
        "mean_trade_pct": round(float(r.mean()), 2) if len(r) else None,
        "sum_pct": round(float(ret.sum()), 2),
        "net_pct": round(float(ret.sum() - FEE_PCT * fill.sum()), 2),
        "per_stock_net_pct": round(float((ret.sum() - FEE_PCT * fill.sum()) / stocks), 2),
        "net_small_pct": round(float(ret.sum() - fees.COST_SMALL * fill.sum()), 2),
        "net_slip_pct": round(float(ret.sum() - fees.COST_BASE_SLIP * fill.sum()), 2),
        "net_stress_pct": round(float(ret.sum() - fees.COST_STRESS * fill.sum()), 2),
        "worst_trade_pct": round(float(r.min()), 2) if len(r) else None,
        "worst_day_pct": round(float(daily.min()), 2),
        "best_day_pct": round(float(daily.max()), 2),
        "loss_sum_pct": round(float(r[r < 0].sum()), 2),
    }


# ---------------------------------------------------------------- 基本面快照

def fetch_fundamentals(codes: list[str]) -> pd.DataFrame:
    """腾讯快照里的静态估值（当前值，非历史）；仅用于横截面参考。"""
    import requests

    syms = [common.normalize_symbol(c) for c in codes]
    r = requests.get("https://qt.gtimg.cn/q=" + ",".join(syms),
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    rows = []
    for line in r.content.decode("gbk", errors="replace").strip().splitlines():
        m = re.search(r'v_([a-z0-9]+)="([^"]*)"', line)
        if not m:
            continue
        f = m.group(2).split("~")

        def num(i):
            try:
                return float(f[i])
            except (ValueError, IndexError):
                return np.nan

        rows.append({"code": f[2], "name": f[1], "price": num(3), "pe_ttm": num(39),
                     "pb": num(46), "mktcap_yi": num(45), "float_cap_yi": num(44),
                     "turnover_pct": num(38), "quote_time": f[30]})
    return pd.DataFrame(rows)


def make_figures(out_dir: Path, scan_df: pd.DataFrame, var_df: pd.DataFrame,
                 daily_paths: dict, detail: pd.DataFrame) -> None:
    import plot_utils as pu
    plt = pu.setup_matplotlib()
    fig_dir = out_dir / "figures"
    red, green, blue, gray = pu.COLORS["up"], pu.COLORS["down"], pu.COLORS["price"], pu.COLORS["muted"]

    # 图1：低开日 C 的三个关键分档
    feats = [("gap_pct", "开盘缺口（%）"), ("px_ma20", "前收距 MA20（%）"), ("pool_breadth", "池内站上MA20占比（%）")]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    for ax, (feat, title) in zip(axes, feats):
        g = scan_df[(scan_df["population"] == "低开C") & (scan_df["feature"] == feat)].dropna(subset=["win_rate_pct"])
        x = np.arange(len(g))
        bars = ax.bar(x, g["win_rate_pct"], color=[green if v < 60 else red for v in g["win_rate_pct"]], width=0.6)
        for b, (_, r) in zip(bars, g.iterrows()):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1.5,
                    f"{r['trades']}笔\n{r['mean_trade_pct']:+.2f}%", ha="center", fontsize=8)
        ax.set_xticks(x, g["bucket"], fontsize=8.5)
        ax.set_ylim(0, 100)
        ax.set_title(title, fontsize=11)
        ax.set_ylabel("胜率（%）" if feat == "gap_pct" else "")
        pu.style_axes(ax)
    fig.suptitle("图1  低开日「C 低开修复」的单变量分档：哪些状态会更差", fontsize=13)
    pu.save_figure(fig, fig_dir / "fig1_lowopen_bins.png")
    plt.close(fig)

    # 图2：平开日 A 的目标空间 → 成交/均值
    g = scan_df[(scan_df["population"] == "平开A") & (scan_df["feature"] == "space_atr")]
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    x = np.arange(len(g))
    ax.bar(x, g["trades"], color=blue, width=0.55, label="成交笔数")
    ax.set_ylabel("成交笔数")
    ax.set_xticks(x, g["bucket"], fontsize=9)
    ax.set_title("图2  平开日区间正T：目标空间 <0.5ATR 的单子扣费后≈0", fontsize=12)
    ax2 = ax.twinx()
    ax2.plot(x, g["mean_trade_pct"], "o-", color=red, lw=1.6, label="单笔均值（%）")
    for xi, v in zip(x, g["mean_trade_pct"]):
        ax2.annotate(f"{v:+.2f}%", (xi, v), textcoords="offset points", xytext=(0, 8), ha="center", fontsize=9, color=red)
    ax2.axhline(FEE_PCT, color=gray, ls="--", lw=1)
    ax2.set_ylabel("单笔均值（%）")
    pu.style_axes(ax)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig2_flat_space.png")
    plt.close(fig)

    # 图3：胜率 × 净收益（横向条形，避免散点标签互相遮挡）
    key = ["v1定稿(对照)", "区间空间>=0.5ATR", "C早退(10:00回落即平)",
           "空间0.5+低开池弱日不做", "空间0.5+高开前日跌2%不做",
           "空间0.5+高开前日跌2%不做+低开池弱不做",
           "PE<=15选股(v1规则)", "PE<=15选股+空间0.5", "PE<=15选股+v2规则"]
    sub = var_df[var_df["variant"].isin(key)].set_index("variant").loc[[k for k in key if k in set(var_df["variant"])]]
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6), sharey=True)
    y = np.arange(len(sub))[::-1]
    colors = [red if v.startswith("v1") else (green if v.startswith("PE<=") else
              (blue if "不做" in v and "+" in v else gray)) for v in sub.index]
    axes[0].barh(y, sub["win_rate_pct"], color=colors, height=0.6)
    for yi, v in zip(y, sub["win_rate_pct"]):
        axes[0].text(v + 0.3, yi, f"{v}%", va="center", fontsize=9)
        _ = t_pct = None
    axes[0].set_xlim(50, 75)
    axes[0].set_title("胜率（%）", fontsize=11)
    axes[1].barh(y, sub["net_pct"], color=colors, height=0.6)
    for yi, v, t, ps in zip(y, sub["net_pct"], sub["trades"], sub["per_stock_net_pct"]):
        axes[1].text(v + 1, yi, f"{v}%（{t}笔 / 单票{ps}%）", va="center", fontsize=8.5)
    axes[1].set_xlim(0, 160)
    axes[1].set_title("21 日扣费后累计收益（%）", fontsize=11)
    axes[0].set_yticks(y, sub.index, fontsize=9)
    for ax in axes:
        pu.style_axes(ax, grid_axis="x")
    fig.suptitle("图3  胜率与净收益的取舍：加了「允许不做」后胜率上台阶、净收益基本持平", fontsize=12.5)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig3_tradeoff.png")
    plt.close(fig)

    # 图4：累计路径
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for name, color, lw in (("v1定稿(对照)", gray, 1.8),
                            ("空间0.5+高开前日跌2%不做+低开池弱不做", red, 2.2)):
        if name in daily_paths:
            ser = daily_paths[name].sort_index().cumsum()
            ax.plot(range(len(ser)), ser.values, color=color, lw=lw, label=name)
            tick = list(range(0, len(ser), 3))
            ax.set_xticks(tick, [str(d)[5:] for d in ser.index[tick]], fontsize=9)
    ax.set_title("图4  21 日累计收益路径（13 只合计，未扣费）", fontsize=12)
    ax.set_xlabel("交易日（MM-DD）")
    ax.set_ylabel("累计收益（%）")
    ax.legend(fontsize=9)
    pu.style_axes(ax)
    pu.save_figure(fig, fig_dir / "fig4_cum_path.png")
    plt.close(fig)


# ---------------------------------------------------------------- 主流程

SCHEME_D = {"603799", "002532", "601233"}   # 半年前二次筛选里通过 D（低估值）方案的 3 只


def main(argv=None) -> None:
    common.init_console()
    p = argparse.ArgumentParser(description="T0 定稿策略 v2：特征扫描 + 允许不操作",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--playbook-dir", default="experiments/2026-12-21_t0-multistock-playbook")
    p.add_argument("--out-dir", default="experiments/2026-12-21_t0-playbook-v2-winrate")
    p.add_argument("--end", default="2026-12-21")
    args = p.parse_args(argv)

    pb_dir, out_dir = Path(args.playbook_dir), Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(pb_dir / "all_days.csv", dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    df["date"] = df["date"].astype(str)
    n_days, n_codes = len(df), df["code"].nunique()
    days_list = sorted(df["date"].unique())
    last5 = days_list[-5:]

    df = attach_features(df, args.end)
    df = recompute_c(df, pb_dir / "per_stock")
    df.to_csv(out_dir / "all_days_v2.csv", index=False, encoding="utf-8")

    # 三个决策人群的 v1 口径收益（用于单变量扫描）
    pops = {
        "低开C": df[df["gap_pct"] <= GAP_DOWN].assign(_ret=df["ret_C"], _fill=df["fill_C"]),
        "平开A": df[df["gap_pct"].abs() < GAP_UP].assign(_ret=df["ret_A"], _fill=df["fill_A"]),
        "高开B": df[df["gap_pct"] >= GAP_UP].assign(_ret=df["ret_B3"].fillna(0.0),
                                                    _fill=df["fill_B3"].fillna(False)),
    }
    scan_rows = []
    for label, sub in pops.items():
        for feat in FEATURE_BINS:
            if feat in sub.columns:
                scan_rows += scan(sub, feat, label)
    scan_df = pd.DataFrame(scan_rows)
    scan_df.to_csv(out_dir / "feature_scan.csv", index=False, encoding="utf-8")

    # 基本面快照（静态当前值）：用于选股层 PE/PB 门槛，先取，供变体使用
    try:
        fund = fetch_fundamentals(sorted(df["code"].unique()))
        fund["pass_D低估值"] = fund["code"].isin(SCHEME_D)
        fund.to_csv(out_dir / "fundamentals_snapshot.csv", index=False, encoding="utf-8")
        fund_ok = fund
    except Exception as exc:
        print(f"[warn] 基本面快照获取失败: {exc}")
        fund_ok = None
    pe15 = sorted(fund_ok.loc[fund_ok["pe_ttm"] <= 15, "code"]) if fund_ok is not None else []
    print(f"PE(TTM)<=15 的票（{len(pe15)} 只）: {', '.join(pe15) if pe15 else '无'}")

    # 变体：A 系（区间正T）的「目标空间」门槛网格 + C/B 侧的单变量过滤
    variants = {"v1定稿(对照)": dict(c_mode="base")}
    for sp in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        variants[f"区间空间>={sp}ATR"] = dict(c_mode="base", flat_keep=sp, upa_keep=sp)
    variants.update({
        "C早退(10:00回落即平)": dict(c_mode="exit10"),
        "C确认(10:00收回才做)": dict(c_mode="conf10"),
        "空间0.5+低开MA20过滤": dict(c_mode="base", low_keep="ma20up", flat_keep=0.5, upa_keep=0.5),
        "空间0.5+低开不恐慌": dict(c_mode="base", low_keep="no_panic", flat_keep=0.5, upa_keep=0.5),
        "空间0.5+高开前日跌2%不做": dict(c_mode="base", b_keep="nofade", flat_keep=0.5, upa_keep=0.5),
        "空间0.5+低开只做缺口<=-1%": dict(c_mode="base", low_keep="gap_deep", flat_keep=0.5, upa_keep=0.5),
        "空间0.5+低开池弱日不做": dict(c_mode="base", low_keep="pool_nomild", flat_keep=0.5, upa_keep=0.5),
        "空间0.5+低开深缺口+高开前日跌2%不做": dict(c_mode="base", low_keep="gap_deep", b_keep="nofade",
                                        flat_keep=0.5, upa_keep=0.5),
        "空间0.5+高开前日跌2%不做+低开池弱不做": dict(c_mode="base", low_keep="pool_nomild", b_keep="nofade",
                                          flat_keep=0.5, upa_keep=0.5),
        "空间0.5+C早退": dict(c_mode="exit10", flat_keep=0.5, upa_keep=0.5),
        "最终档+C目标0.4ATR": dict(c_mode="t04", low_keep="pool_nomild", b_keep="nofade",
                              flat_keep=0.5, upa_keep=0.5),
        "最终档+C目标0.5ATR": dict(c_mode="t05", low_keep="pool_nomild", b_keep="nofade",
                              flat_keep=0.5, upa_keep=0.5),
        "最终档+C目标0.8ATR": dict(c_mode="t08", low_keep="pool_nomild", b_keep="nofade",
                              flat_keep=0.5, upa_keep=0.5),
        "PE<=15选股(v1规则)": dict(c_mode="base", _codes=pe15),
        "PE<=15选股+空间0.5": dict(c_mode="base", flat_keep=0.5, upa_keep=0.5, _codes=pe15),
        "PE<=15选股+v2规则": dict(c_mode="base", low_keep="pool_nomild", b_keep="nofade",
                              flat_keep=0.5, upa_keep=0.5, _codes=pe15),
    })
    rows, daily_paths = [], {}
    for name, kw in variants.items():
        kw = dict(kw)
        codes_sub = kw.pop("_codes", None)
        sub = df[df["code"].isin(codes_sub)] if codes_sub else df
        ret, fill = compose(sub, **kw)
        rows.append({"variant": name, **stats(ret, fill, sub["date"], len(sub), sub["code"].nunique())})
        daily_paths[name] = ret.groupby(sub["date"]).sum()
    var_df = pd.DataFrame(rows)
    var_df.to_csv(out_dir / "variant_summary.csv", index=False, encoding="utf-8")

    # 5 日窗口（最后 5 个交易日）
    m5 = df["date"].isin(last5)
    rows5 = []
    for name, kw in variants.items():
        kw = dict(kw)
        codes_sub = kw.pop("_codes", None)
        sub = df[df["code"].isin(codes_sub)] if codes_sub else df
        ms = sub["date"].isin(last5)
        ret, fill = compose(sub, **kw)
        rows5.append({"variant": name, **stats(ret[ms], fill[ms], sub.loc[ms, "date"], int(ms.sum()),
                                              sub["code"].nunique())})
    var5_df = pd.DataFrame(rows5)


    # 分票 / 分日型明细（v2 候选 = 区间正T 目标空间 >= 0.5ATR 才做）
    best_kw = dict(c_mode="base", low_keep="pool_nomild", b_keep="nofade", flat_keep=0.5, upa_keep=0.5)
    ret_b, fill_b = compose(df, **best_kw)
    detail = df[["code", "name", "date", "day_type", "gap_pct", "px_ma20", "space_atr"]].copy()
    detail["ret"] = ret_b
    detail["fill"] = fill_b
    # 净胜率 = 扣费后仍盈利（单笔 > 往返成本）的笔数占比；这是本仓库的默认胜率口径
    filled = detail[detail["fill"]]
    by_stock = filled.groupby(["code", "name"]).agg(
        trades=("ret", "size"),
        win=("ret", lambda s: round(float((s > 0).mean() * 100), 1)),
        net_win=("ret", lambda s: round(float((s > FEE_PCT).mean() * 100), 1)),
        loss=("ret", lambda s: int((s <= FEE_PCT).sum())),
        mean=("ret", "mean"),
        mean_net=("ret", lambda s: round(float(s.mean() - FEE_PCT), 2)),
        total=("ret", "sum"),
        total_net=("ret", lambda s: round(float(s.sum() - FEE_PCT * len(s)), 2)),
    ).reset_index()
    by_stock["mean"] = by_stock["mean"].round(2)
    by_stock["total"] = by_stock["total"].round(2)
    if fund_ok is not None:   # 把 v2 分票结果并回基本面表，便于看「估值档 × 胜率」
        fund_ok = fund_ok.merge(by_stock[["code", "trades", "win", "net_win", "mean_net", "total_net"]],
                                on="code", how="left")
        fund_ok["pe_bucket"] = pd.cut(fund_ok["pe_ttm"], [0, 15, 20, 25, 100],
                                      labels=["<=15", "15~20", "20~25", ">25"])
        fund_ok.to_csv(out_dir / "fundamentals_snapshot.csv", index=False, encoding="utf-8")
    by_type = detail.groupby("day_type").agg(days=("ret", "size"), fills=("fill", "sum"),
                                            sum_ret=("ret", "sum")).reset_index()
    by_type["mean_on_filled"] = (detail[detail["fill"]].groupby("day_type")["ret"].mean()
                                 .reindex(by_type["day_type"]).round(2).values)
    detail.to_csv(out_dir / "v2_trade_detail.csv", index=False, encoding="utf-8")

    # ------------------------------------------------------------ 图
    try:
        make_figures(out_dir, scan_df, var_df, daily_paths, detail)
    except Exception as exc:
        print(f"[warn] 画图失败: {type(exc).__name__}: {exc}")

    results = {
        "meta": {"end": args.end, "days": n_days, "codes": n_codes, "trading_days": len(days_list),
                 "window": [days_list[0], days_list[-1]], "last5": last5,
                 "source": str(pb_dir / "all_days.csv"), "fee_pct": FEE_PCT,
                 "target_atr": TARGET_ATR, "stop_atr": STOP_ATR,
                 "fee_model": {"cost_base_pct": fees.COST_BASE, "cost_small_pct": fees.COST_SMALL,
                               "cost_base_slip_pct": fees.COST_BASE_SLIP, "cost_stress_pct": fees.COST_STRESS,
                               "breakdown": [fees.breakdown(50000.0), fees.breakdown(10000.0),
                                             fees.breakdown(50000.0, slippage_per_side=0.0002)]}},
        "variants": var_df.to_dict(orient="records"), "variants_last5": rows5,
        "by_stock_v2": by_stock.to_dict(orient="records"),
        "by_day_type_v2": by_type.to_dict(orient="records"),
        "feature_scan": scan_df.to_dict(orient="records"),
        "fundamentals": (fund_ok.to_dict(orient="records") if fund_ok is not None else None),
    }
    (out_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str) + "\n",
                                          encoding="utf-8")

    # ------------------------------------------------------------ 控制台输出
    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", None)
    print(f"样本 {n_codes} 只 × {len(days_list)} 日 = {n_days} 个股票日 ({days_list[0]} ~ {days_list[-1]})")
    print("\n=== 变体对照（21 日全窗口）===")
    print(var_df.to_string(index=False))
    print("\n=== 变体对照（近 5 日）===")
    print(var5_df.to_string(index=False))
    print("\n=== 单变量分档 top（按胜率差）===")
    for pop in pops:
        sub = scan_df[scan_df["population"] == pop].dropna(subset=["win_rate_pct"])
        print(f"-- {pop}")
        for feat in FEATURE_BINS:
            g = sub[sub["feature"] == feat]
            if len(g) < 2:
                continue
            spread = g["mean_trade_pct"].max() - g["mean_trade_pct"].min()
            if spread >= 0.4:
                print(f"   {feat:14s} " + "  ".join(
                    f"{r.bucket}:{r.trades}笔/{r.win_rate_pct}%/{r.mean_trade_pct:+.2f}" for r in g.itertuples()))
    print(f"\n=== 费用敏感性（往返成本 基准 {fees.COST_BASE}% / 小仓位 {fees.COST_SMALL}%"
          f" / 计滑点 {fees.COST_BASE_SLIP}% / 压力 {fees.COST_STRESS}%）===")
    key_c = var_df[var_df["variant"].isin(["v1定稿(对照)", "区间空间>=0.5ATR",
                                          "空间0.5+高开前日跌2%不做+低开池弱不做",
                                          "PE<=15选股+v2规则"])]
    print(key_c[["variant", "stocks", "trades", "sum_pct", "net_pct", "net_small_pct",
                 "net_slip_pct", "net_stress_pct", "per_stock_net_pct"]].to_string(index=False))
    print("\n=== v2 候选（区间正T 目标空间≥0.5ATR 才做）分票 ===")
    print(by_stock[["code", "name", "trades", "net_win", "loss", "mean_net", "total_net"]]
          .sort_values("net_win", ascending=False).to_string(index=False))
    print("\n=== v2 候选分日型 ===")
    print(by_type.to_string(index=False))
    if fund_ok is not None:
        print("\n=== 静态基本面（当前快照，非历史）===")
        print(fund_ok[["code", "name", "pe_ttm", "pb", "mktcap_yi", "pass_D低估值",
                       "trades", "net_win", "mean_net", "total_net"]].to_string(index=False))
    print(f"\n已写出: {out_dir}/(feature_scan.csv, variant_summary.csv, all_days_v2.csv, results.json)")


if __name__ == "__main__":
    main()
