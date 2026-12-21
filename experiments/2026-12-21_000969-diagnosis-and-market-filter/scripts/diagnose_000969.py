# -*- coding: utf-8 -*-
"""000969 安泰科技：低胜率归因 + 单票改进候选 + 大盘/板块过滤的全池影响。

离线可复现：只读
  experiments/2026-12-21_t0-playbook-v2-winrate/all_days_v2.csv（逐票逐日）
  experiments/2026-12-21_t0-multistock-playbook/per_stock/<code>/m5.csv（5 分钟线）
  data/a_sz000969_daily_qfq_*.csv、data/a_sh000001_daily_*.csv、data/a_sh000819_daily_*.csv

用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-21_000969-diagnosis-and-market-filter/scripts/diagnose_000969.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import fees  # noqa: E402
import t0_playbook_v2 as V  # noqa: E402

OUT = ROOT / "experiments/2026-12-21_000969-diagnosis-and-market-filter"
V2_DIR = ROOT / "experiments/2026-12-21_t0-playbook-v2-winrate"
PB_DIR = ROOT / "experiments/2026-12-21_t0-multistock-playbook"
CODE = "000969"

# 行业分组（申万一级口径）：有色 8 只可用中证有色金属指数 sh000819 做板块代理，其余板块无对应指数
GROUPS = {
    "有色/金属": ["000960", "000969", "002532", "600711", "601168", "603799", "600988"],
    "电子": ["002156", "002241", "600563"],
    "传媒": ["002517", "002558"],
    "化工": ["601233"],
}

KW_V2A = dict(c_mode="base", low_keep="pool_nomild", b_keep="nofade", flat_keep=0.5, upa_keep=0.5)


# ---------------------------------------------------------------- 数据读取
def load_pool() -> pd.DataFrame:
    df = pd.read_csv(V2_DIR / "all_days_v2.csv", dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    df["date"] = df["date"].astype(str)
    return df


def load_index(prefix: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_{prefix}_index_daily_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    d["ret1"] = d["close"].pct_change() * 100
    d["gap"] = (d["open"] / d["close"].shift(1) - 1) * 100
    d["mom5"] = (d["close"] / d["close"].shift(5) - 1) * 100
    d["mom20"] = (d["close"] / d["close"].shift(20) - 1) * 100
    d["amp"] = (d["high"] - d["low"]) / d["close"].shift(1) * 100
    return d[["date", "open", "close", "ret1", "gap", "mom5", "mom20", "amp"]]


def load_m5(code: str) -> pd.DataFrame:
    p = PB_DIR / "per_stock" / code / "m5.csv"
    d = pd.read_csv(p)
    d["date"] = d["date"].astype(str)
    return d


def load_daily(code: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_s*{code}_daily_qfq_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str)
    return d


# ---------------------------------------------------------------- 分时诊断
def day_intraday(m5: pd.DataFrame, date: str) -> dict:
    """单日分时结构：VWAP 上方占比、尾盘涨跌、早盘量占比、开盘 30 分钟路径。"""
    d = m5[m5["date"] == date].reset_index(drop=True)
    if d.empty:
        return {}
    pv = (d["close"] * d["volume"]).cumsum() / d["volume"].cumsum()
    above = (d["close"] >= pv).astype(float)
    w = d["volume"] / d["volume"].sum()
    last30 = d[d["hm"] <= "14:30"]
    c1430 = float(last30["close"].iloc[-1]) if len(last30) else float(d["close"].iloc[0])
    first6 = d.iloc[:6]
    o = float(d["open"].iloc[0])
    return {
        "vwap_above_pct": round(float((above * w).sum() * 100), 1),
        "tail30_ret": round((float(d["close"].iloc[-1]) / c1430 - 1) * 100, 2) if c1430 else None,
        "open30_vol_pct": round(float(w.iloc[:6].sum() * 100), 1),
        "open30_range_atr": round(float((first6["high"].max() - first6["low"].min()) / o * 100), 2),
        "close_vs_open": round((float(d["close"].iloc[-1]) / o - 1) * 100, 2),
        "day_ret": round((float(d["close"].iloc[-1]) / float(d["open"].iloc[0]) - 1) * 100, 2),
    }


def early_low(m5: pd.DataFrame, date: str, until: str = "10:00") -> float | None:
    d = m5[(m5["date"] == date) & (m5["hm"] <= until)]
    return float(d["low"].min()) if len(d) else None


def trade_path(m5: pd.DataFrame, date: str, entry_hm: str | None, entry_px: float | None,
               short: bool = False) -> dict:
    """入场后的最大有利/不利偏移（MFE/MAE，%），判断「一进就亏」还是「进对了没拿住」。"""
    if not entry_hm or entry_px is None or entry_px != entry_px:
        return {}
    d = m5[(m5["date"] == date) & (m5["hm"] >= entry_hm)].reset_index(drop=True)
    if d.empty:
        return {}
    if short:
        mfe = (entry_px - d["low"].min()) / entry_px * 100
        mae = (d["high"].max() - entry_px) / entry_px * 100
    else:
        mfe = (d["high"].max() - entry_px) / entry_px * 100
        mae = (entry_px - d["low"].min()) / entry_px * 100
    return {"mfe_pct": round(float(mfe), 2), "mae_pct": round(float(mae), 2)}


# ---------------------------------------------------------------- 1. 000969 归因
def diagnose(s: pd.DataFrame) -> dict:
    m5 = load_m5(CODE)
    rows = []
    for _, r in s.iterrows():
        d = day_intraday(m5, r["date"])
        c_path = trade_path(m5, r["date"], r.get("c_entry_time"), float(r["open"]) if r["fill_C"] else None)
        b_path = trade_path(m5, r["date"], r.get("b3_entry_time"), float(r["open"]) if r["fill_B3"] else None, short=True)
        l30 = early_low(m5, r["date"])
        stop_px = round(l30 - 0.05, 2) if l30 else None
        rows.append({**r[["date", "gap_pct", "day_type", "atr_pct", "amplitude_pct", "space_atr",
                          "px_ma20", "ret_A", "fill_A", "ret_B3", "fill_B3", "ret_C", "fill_C",
                          "c1000_vs_open"]].to_dict(),
                     **d, "c_stop_pct": round((float(r["open"]) - stop_px) / float(r["open"]) * 100, 2) if stop_px else None,
                     "c_mfe": c_path.get("mfe_pct"), "c_mae": c_path.get("mae_pct"),
                     "b_mfe": b_path.get("mfe_pct"), "b_mae": b_path.get("mae_pct")})
    day_df = pd.DataFrame(rows)
    v2r, v2f = V.compose(s, **KW_V2A)
    day_df["_ret"] = v2r.to_numpy()
    day_df["_fill"] = v2f.to_numpy()
    # 各规则单独成绩
    per_rule = {}
    for col, fcol, label in (("ret_A", "fill_A", "A 区间正T"), ("ret_B3", "fill_B3", "B 10:00确认反T"),
                             ("ret_C", "fill_C", "C 低开修复"), ("ret_D", "fill_D", "D VWAP偏离"),
                             ("ret_b1000a", "fill_b1000a", "v1 定稿")):
        rr = s[col].astype(float)
        ff = s[fcol].fillna(False).astype(bool)
        v = rr[ff]
        per_rule[label] = {"trades": int(len(v)), "win_pct": round(float((v > 0).mean() * 100), 1) if len(v) else None,
                           "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1) if len(v) else None,
                           "mean_pct": round(float(v.mean()), 2) if len(v) else None,
                           "sum_pct": round(float(v.sum()), 2) if len(v) else None}
    return {"days": day_df, "per_rule": per_rule}


def c_stop_profile(pool: pd.DataFrame) -> pd.DataFrame:
    """每只票 C 单的止损宽度（开盘价 - (前 30 分钟低点 - 0.05)）与 ATR% 的比值。"""
    rows = []
    for code, g in pool.groupby("code"):
        m5 = load_m5(code)
        dist = []
        for _, r in g[g["fill_C"].astype(bool)].iterrows():
            l30 = early_low(m5, r["date"])
            if l30:
                dist.append((float(r["open"]) - (l30 - 0.05)) / float(r["open"]) * 100)
        if not dist:
            continue
        rows.append({"code": code, "name": g["name"].iloc[0], "c_trades": len(dist),
                     "stop_dist_pct": round(float(np.median(dist)), 2),
                     "atr_pct": round(float(g["atr_pct"].median()), 2),
                     "stop_over_atr": round(float(np.median(dist) / g["atr_pct"].median()), 3)})
    return pd.DataFrame(rows)


def pool_intraday(pool: pd.DataFrame) -> pd.DataFrame:
    """每只票 21 日的日内结构均值：VWAP 上方占比、早盘 30 分钟成交占比、收盘相对开盘。"""
    rows = []
    for code, g in pool.groupby("code"):
        m5 = load_m5(code)
        vals = [day_intraday(m5, d) for d in g["date"]]
        vals = [v for v in vals if v]
        if not vals:
            continue
        f = pd.DataFrame(vals)
        rows.append({"code": code, "name": g["name"].iloc[0],
                     "vwap_above_pct": round(float(f["vwap_above_pct"].mean()), 1),
                     "open30_vol_pct": round(float(f["open30_vol_pct"].mean()), 1),
                     "tail30_ret": round(float(f["tail30_ret"].mean()), 3),
                     "close_vs_open_pct": round(float(f["close_vs_open"].mean()), 2)})
    return pd.DataFrame(rows)


def liquidity(code: str) -> dict:
    d = load_daily(code)
    d = d.tail(21)
    return {"avg_amount_yi": round(float(d["amount"].mean()) / 1e8, 2),
            "avg_turnover_pct": round(float(d["turnover"].mean()) * 100, 2),
            "avg_amp_pct": round(float(((d["high"] - d["low"]) / d["close"].shift(1)).mean() * 100), 2)}


# ---------------------------------------------------------------- 2. 单票候选
def candidate_969(s: pd.DataFrame) -> list[dict]:
    gap = s["gap_pct"].astype(float)
    a, b, c = s["ret_A"].astype(float), s["ret_B3"].astype(float), s["ret_C"].astype(float)
    v1 = s["ret_b1000a"].astype(float)
    f1 = s["fill_b1000a"].fillna(False).astype(bool)
    v2r, v2f = V.compose(s, **KW_V2A)
    up, down = gap >= 0.5, gap <= -0.5
    c_vwap = s["c_vwap_ok"].fillna(False).astype(bool)
    cands = {
        "S0 v1 定稿": (v1, f1),
        "S1 只做高开反T": (np.where(up, b, 0.0), up & s["fill_B3"].fillna(False).astype(bool)),
        "S2 低开改做区间A": (np.where(up, b, np.where(down, a, v1)), up & s["fill_B3"].fillna(False).astype(bool) | down & s["fill_A"].astype(bool) | (~up & ~down) & f1),
        "S3 低开C需站上VWAP": (np.where(up, b, np.where(down, np.where(c_vwap, c, 0.0), v1)),
                              up & s["fill_B3"].fillna(False).astype(bool) | down & c_vwap | (~up & ~down) & f1),
        "S4 只在|缺口|>=1.5%做": (np.where(up & (gap >= 1.5), b, np.where(down & (gap <= -1.5), c, 0.0)),
                                 (up & (gap >= 1.5) & s["fill_B3"].fillna(False).astype(bool)) |
                                 (down & (gap <= -1.5) & s["fill_C"].astype(bool))),
        "S5 v2-A（现行）": (v2r, v2f),
        "S6 剔除该票": (pd.Series(0.0, index=s.index), pd.Series(False, index=s.index)),
    }
    out = []
    for name, (ret, fill) in cands.items():
        ret = pd.Series(ret, index=s.index) if not isinstance(ret, pd.Series) else ret
        fill = pd.Series(fill, index=s.index) if not isinstance(fill, pd.Series) else fill
        v = ret[fill]
        out.append({"variant": name, "trades": int(fill.sum()),
                    "win_pct": round(float((v > 0).mean() * 100), 1) if len(v) else None,
                    "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1) if len(v) else None,
                    "mean_pct": round(float(v.mean()), 2) if len(v) else None,
                    "net_sum_pct": round(float(ret.sum() - fees.COST_BASE * fill.sum()), 2)})
    return out


# ---------------------------------------------------------------- 3. 大盘 / 板块特征
def attach_market(pool: pd.DataFrame) -> pd.DataFrame:
    idx = load_index("sh000001").rename(columns={c: f"idx_{c}" for c in ("open", "close", "ret1", "gap", "mom5", "mom20", "amp")})
    sec = load_index("sh000819").rename(columns={c: f"sec_{c}" for c in ("open", "close", "ret1", "gap", "mom5", "mom20", "amp")})
    d = pool.merge(idx, on="date", how="left").merge(sec, on="date", how="left")
    d["rel20"] = d["ret20"] - d["sec_mom20"]
    d["is_metal"] = d["code"].isin(GROUPS["有色/金属"])
    return d


def bin_table(df: pd.DataFrame, col: str, bins: list[float], ret: pd.Series, fill: pd.Series) -> list[dict]:
    out = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = fill & (df[col] >= lo) & (df[col] < hi)
        v = ret[m]
        out.append({"bin": f"[{lo},{hi})", "trades": int(len(v)),
                    "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1) if len(v) else None,
                    "mean_pct": round(float(v.mean()), 2) if len(v) else None,
                    "sum_pct": round(float(v.sum()), 2) if len(v) else None})
    return out


# ---------------------------------------------------------------- 画图
def make_figures(pool, s, day_df, liq_df, g_rows, base_ret, base_fill) -> None:
    import plot_utils as pu
    plt = pu.setup_matplotlib()
    fig_dir = OUT / "figures"
    C = pu.COLORS

    # 图1：000969 逐日（上：逐笔收益，下：C 单 MFE/MAE）
    fig, axes = plt.subplots(2, 1, figsize=(11, 6.4), height_ratios=[1, 1])
    ax = axes[0]
    x = np.arange(len(day_df))
    v = day_df["_ret"].to_numpy(float)
    f = day_df["_fill"].to_numpy(bool)
    ax.bar(x, np.where(f, v, 0), color=[C["up"] if (vv > 0 and ff) else (C["down"] if ff else C["grid"])
                                        for vv, ff in zip(v, f)], width=0.62)
    ax.axhline(fees.COST_BASE, color=C["muted"], ls="--", lw=1)
    ax.axhline(0, color=C["text"], lw=0.8)
    for xi, (vv, ff) in enumerate(zip(v, f)):
        if ff:
            ax.text(xi, vv + (0.12 if vv >= 0 else -0.3), f"{vv:+.2f}", ha="center", fontsize=8)
    ax.set_xticks(x, [d[5:] for d in day_df["date"]], rotation=45, fontsize=8)
    ax.set_ylabel("当日收益（%）")
    ax.set_title("000969 安泰科技：v2-A 逐日结果（灰柱=当日跳过不操作）", fontsize=11)
    pu.style_axes(ax)

    ax = axes[1]
    cr = day_df[day_df["fill_C"].astype(bool)]
    ax.scatter(cr["c_mae"], cr["c_mfe"], s=80, color=C["price"], alpha=0.85, zorder=3)
    for _, r in cr.iterrows():
        ax.annotate(r["date"][5:], (r["c_mae"], r["c_mfe"]), textcoords="offset points",
                    xytext=(6, 4), fontsize=8, color=C["text"])
    lim = max(6.0, float(max(cr["c_mfe"].max(), cr["c_mae"].max())) + 1)
    ax.plot([0, lim], [0, lim], color=C["muted"], ls=":", lw=1, label="MFE = MAE")
    stop_med = float(pd.to_numeric(cr["c_stop_pct"], errors="coerce").median())
    ax.axvline(stop_med, color=C["down"], ls="--", lw=1, label=f"C 实际止损距离（中位 {stop_med:.2f}%）")
    ax.set_xlim(0, lim); ax.set_ylim(0, lim)
    ax.set_xlabel("入场后最大不利偏移 MAE（%）")
    ax.set_ylabel("入场后最大有利偏移 MFE（%）")
    ax.set_title("C 单（低开修复）入场后的 MFE/MAE：点在对角线之上=「先下探再拉起」，止损被扫后行情才走对", fontsize=10)
    ax.legend(fontsize=8)
    pu.style_axes(ax)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig1_000969_daily.png")
    plt.close(fig)

    # 图2：池内 13 只 净胜率 vs 日均成交额
    g = s.groupby if False else None
    per = (pd.DataFrame({"code": pool["code"], "ret": base_ret.to_numpy(), "fill": base_fill.to_numpy()})
           .query("fill").groupby("code")["ret"]
           .agg(trades="size", w=lambda x: (x > fees.COST_BASE).mean() * 100).reset_index())
    m = per.merge(liq_df, on="code").merge(
        pool.groupby("code")["name"].first().reset_index(), on="code")
    fig, ax = plt.subplots(figsize=(8.6, 5.2))
    ax.scatter(m["avg_amount_yi"], m["w"], s=m["avg_amp_pct"] * 26, color=C["price"], alpha=0.55, zorder=3)
    for _, r in m.iterrows():
        col = C["up"] if r["code"] == CODE else C["text"]
        ax.annotate(f"{r['name']}", (r["avg_amount_yi"], r["w"]), textcoords="offset points",
                    xytext=(0, 12), ha="center", fontsize=8.5, color=col,
                    fontweight="bold" if r["code"] == CODE else "normal")
    ax.axhline(68.1, color=C["muted"], ls="--", lw=1, label="全池 68.1%")
    ax.set_xlabel("21 日日均成交额（亿元）　气泡大小=日均振幅")
    ax.set_ylabel("v2-A 扣费后胜率（%）")
    ax.set_title("成交额最小的票，胜率也不高：000969 只有 3.2 亿/日，是全池最低", fontsize=11)
    ax.legend(fontsize=9)
    pu.style_axes(ax)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig2_liquidity_vs_winrate.png")
    plt.close(fig)

    # 图3：方案对照
    fig, axes = plt.subplots(1, 2, figsize=(12.4, 4.4))
    names = [r["variant"] for r in g_rows]
    y = np.arange(len(names))[::-1]
    axes[0].barh(y, [r["net_win_pct"] for r in g_rows], color=C["up"], height=0.6)
    for yi, r in zip(y, g_rows):
        axes[0].text(r["net_win_pct"] + 0.2, yi, f"{r['net_win_pct']}%", va="center", fontsize=9)
    axes[0].set_xlim(60, 78)
    axes[0].set_title("扣费后胜率（%）", fontsize=11)
    axes[1].barh(y, [r["net_sum_pct"] for r in g_rows], color=C["price"], height=0.6)
    for yi, r in zip(y, g_rows):
        axes[1].text(r["net_sum_pct"] + 1, yi, f"{r['net_sum_pct']}%（{r['trades']}笔）", va="center", fontsize=9)
    axes[1].set_xlim(0, 145)
    axes[1].set_title("21 日扣费后累计（%）", fontsize=11)
    axes[0].set_yticks(y, names, fontsize=9)
    for ax in axes:
        pu.style_axes(ax, grid_axis="x")
    fig.suptitle("加入「000969 例外」和「大盘前日暴跌不做低开C」后的组合效果", fontsize=12.5)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig3_variants.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "figures").mkdir(exist_ok=True)
    pool = attach_market(load_pool())
    s = pool[pool["code"] == CODE].sort_values("date").reset_index(drop=True)

    # 1) 归因
    diag = diagnose(s)
    liq_969 = liquidity(CODE)
    liq_pool = {c: liquidity(c) for c in sorted(pool["code"].unique())}
    liq_df = pd.DataFrame([{"code": c, **v} for c, v in liq_pool.items()])
    liq_df["group"] = liq_df["code"].map({c: g for g, cs in GROUPS.items() for c in cs})

    # 2) 单票候选
    cands = candidate_969(s)
    intr = pool_intraday(pool)
    cprof = c_stop_profile(pool)
    c_rows = diag["days"][diag["days"]["fill_C"].astype(bool)]
    stop = 0.35 * float(s["atr_pct"].mean())
    c_second_dip = int(((c_rows["c_mae"] > stop) & (c_rows["c_mfe"] > 1.0)).sum())

    # 3) 全池 v2-A 基准 + 大盘/板块分档
    base_ret, base_fill = V.compose(pool, **KW_V2A)
    base = {"trades": int(base_fill.sum()),
            "net_win_pct": round(float((base_ret[base_fill] > fees.COST_BASE).mean() * 100), 1),
            "net_sum_pct": round(float(base_ret.sum() - fees.COST_BASE * base_fill.sum()), 2)}
    metal = pool["is_metal"].to_numpy()
    bins = {
        "idx_gap": bin_table(pool, "idx_gap", [-99, -1.0, -0.5, 0.0, 0.5, 1.0, 99], base_ret, base_fill),
        "idx_ret1": bin_table(pool, "idx_ret1", [-99, -1.5, -0.5, 0.5, 1.5, 99], base_ret, base_fill),
        "idx_mom5": bin_table(pool, "idx_mom5", [-99, -2.0, 0.0, 2.0, 99], base_ret, base_fill),
        "sec_gap(有色)": bin_table(pool[metal].reset_index(drop=True), "sec_gap", [-99, -1.0, -0.5, 0.0, 0.5, 1.0, 99],
                                   base_ret[metal].reset_index(drop=True), base_fill[metal].reset_index(drop=True)),
        "sec_mom5(有色)": bin_table(pool[metal].reset_index(drop=True), "sec_mom5", [-99, -3.0, 0.0, 3.0, 99],
                                    base_ret[metal].reset_index(drop=True), base_fill[metal].reset_index(drop=True)),
        "rel20(有色)": bin_table(pool[metal].reset_index(drop=True), "rel20", [-99, -8.0, -3.0, 3.0, 8.0, 99],
                                 base_ret[metal].reset_index(drop=True), base_fill[metal].reset_index(drop=True)),
    }

    # 4) 大盘/板块过滤：挂在 v2-A 的低开 C 上（最容易受伤的一档）
    low = (pool["gap_pct"] <= -0.5).to_numpy()
    ret_c = pool["ret_C"].astype(float)
    filters = {
        "F0 无过滤（v2-A）": np.ones(len(pool), bool),
        "F1 大盘缺口<=-0.5% 不做低开C": ~((pool["idx_gap"] <= -0.5).to_numpy() & low),
        "F2 大盘前日跌<=-1% 不做低开C": ~((pool["idx_ret1"] <= -1.0).to_numpy() & low),
        "F3 大盘5日动量<=-2% 不做低开C": ~((pool["idx_mom5"] <= -2.0).to_numpy() & low),
        "F4 板块缺口<=-0.5% 不做低开C(有色)": ~((pool["sec_gap"] <= -0.5).to_numpy() & low & metal),
        "F5 板块5日动量<=-3% 不做低开C(有色)": ~((pool["sec_mom5"] <= -3.0).to_numpy() & low & metal),
    }
    filt_out = []
    for name, keep in filters.items():
        ret = base_ret.where(keep, 0.0)
        fill = base_fill & keep
        v = ret[fill]
        filt_out.append({"variant": name, "trades": int(fill.sum()),
                         "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1),
                         "mean_pct": round(float(v.mean()), 2),
                         "net_sum_pct": round(float(ret.sum() - fees.COST_BASE * fill.sum()), 2)})

    # 5) 整合：给 000969 开例外（S1 只做高开反T）后全池变化
    integ = []
    m969 = (pool["code"] == CODE).to_numpy()
    up_all = (pool["gap_pct"] >= 0.5).to_numpy()
    b3 = pool["ret_B3"].astype(float).to_numpy()
    fb3 = pool["fill_B3"].fillna(False).astype(bool).to_numpy()
    for name, keep969 in (("整合A：不加例外（v2-A）", None),
                          ("整合B：000969 只做高开反T", "S1"),
                          ("整合C：000969 剔除", "drop")):
        ret = base_ret.copy()
        fill = base_fill.copy()
        if keep969 == "S1":
            ret[m969] = np.where(up_all[m969], b3[m969], 0.0)
            fill[m969] = up_all[m969] & fb3[m969]
        elif keep969 == "drop":
            ret[m969] = 0.0
            fill[m969] = False
        v = ret[fill]
        integ.append({"variant": name, "trades": int(fill.sum()),
                      "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1),
                      "mean_pct": round(float(v.mean()), 2),
                      "net_sum_pct": round(float(ret.sum() - fees.COST_BASE * fill.sum()), 2),
                      "per_stock_net_pct": round(float((ret.sum() - fees.COST_BASE * fill.sum()) / 13), 2)})

    # 6) 组合：000969 例外 + 大盘过滤
    combos = {}
    # 例外定义：000969 只做高开反T（其余 12 只维持 v2-A），与「整合B」同口径
    ret_b = base_ret.to_numpy().copy()
    fill_b = base_fill.to_numpy().copy()
    ret_b[m969] = np.where(up_all[m969], b3[m969], 0.0)
    fill_b[m969] = up_all[m969] & fb3[m969]
    g_variants = {
        "G0 v2-A": (base_ret.to_numpy(), base_fill.to_numpy()),
        "G1 = 000969 只做高开反T": (ret_b, fill_b),
        "G2 = G1 + 大盘前日跌≤-1% 不做低开C": (
            np.where(filters["F2 大盘前日跌<=-1% 不做低开C"], ret_b, 0.0),
            fill_b & filters["F2 大盘前日跌<=-1% 不做低开C"]),
        "G3 = G1 + 板块5日动量≤-3% 不做低开C": (
            np.where(filters["F5 板块5日动量<=-3% 不做低开C(有色)"], ret_b, 0.0),
            fill_b & filters["F5 板块5日动量<=-3% 不做低开C(有色)"]),
        "G4 = G1 + F2 + F5": (
            np.where(filters["F2 大盘前日跌<=-1% 不做低开C"] & filters["F5 板块5日动量<=-3% 不做低开C(有色)"], ret_b, 0.0),
            fill_b & filters["F2 大盘前日跌<=-1% 不做低开C"] & filters["F5 板块5日动量<=-3% 不做低开C(有色)"]),
    }
    g_rows = []
    for name, (r_, f_) in g_variants.items():
        r_ = np.asarray(r_, float); f_ = np.asarray(f_, bool)
        v = r_[f_]
        g_rows.append({"variant": name, "trades": int(f_.sum()),
                       "net_win_pct": round(float((v > fees.COST_BASE).mean() * 100), 1),
                       "mean_pct": round(float(v.mean()), 2),
                       "net_sum_pct": round(float(r_.sum() - fees.COST_BASE * f_.sum()), 2),
                       "per_stock_net_pct": round(float((r_.sum() - fees.COST_BASE * f_.sum()) / 13), 2),
                       "worst_day_pct": round(float(pd.Series(r_).groupby(pool["date"].to_numpy()).sum().min()), 2)})
    # 被 F2 跳过的单子明细（证明不是某一只票的偶然）
    skip_f2 = (~filters["F2 大盘前日跌<=-1% 不做低开C"][:, None] if False else None)
    keepmask = filters["F2 大盘前日跌<=-1% 不做低开C"]
    dropped = pool[(~keepmask) & base_fill.to_numpy()].copy()
    dropped["ret"] = base_ret.to_numpy()[(~keepmask) & base_fill.to_numpy()]
    dropped_tbl = dropped[["code", "name", "date", "gap_pct", "idx_ret1", "sec_ret1", "ret"]].round(2).to_dict(orient="records")

    res = {"meta": {"code": CODE, "days": int(len(s)), "fee_pct": fees.COST_BASE,
                    "window": [str(pool["date"].min()), str(pool["date"].max())]},
           "liquidity_000969": liq_969, "liquidity_pool": liq_df.round(2).to_dict(orient="records"),
           "per_rule": diag["per_rule"], "candidates": cands,
           "pool_intraday": intr.round(2).to_dict(orient="records"),
           "c_stop_profile": cprof.round(3).to_dict(orient="records"),
           "c_second_dip": {"trades": int(len(c_rows)), "mae_gt_stop_and_mfe_gt_1pct": c_second_dip,
                            "stop_pct": round(stop, 2)},
           "pool_base": base, "market_bins": bins, "market_filters": filt_out, "integration": integ,
           "combos": g_rows, "dropped_by_f2": dropped_tbl}
    (OUT / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    diag["days"].to_csv(OUT / "per_day_000969.csv", index=False, encoding="utf-8-sig")
    pool[["code", "name", "date", "day_type", "gap_pct", "idx_gap", "idx_ret1", "idx_mom5",
          "sec_gap", "sec_mom5", "rel20"]].to_csv(OUT / "market_features.csv", index=False, encoding="utf-8-sig")

    # 控制台
    print("=== 000969 逐日 ===")
    print(diag["days"][["date", "gap_pct", "day_type", "vwap_above_pct", "tail30_ret", "open30_vol_pct",
                        "close_vs_open", "ret_A", "fill_A", "ret_B3", "fill_B3", "ret_C", "fill_C",
                        "c_mfe", "c_mae", "b_mfe", "b_mae"]].to_string(index=False))
    print("\n=== 各规则单独 ===")
    print(pd.DataFrame(diag["per_rule"]).T.to_string())
    print("\n=== 流动性 ===")
    print(liq_df.sort_values("avg_amount_yi").to_string(index=False))
    print("\n=== 池内日内结构均值 ===")
    print(intr.sort_values("vwap_above_pct").to_string(index=False))
    print("\n=== C 单止损宽度 vs ATR（池内）===")
    print(cprof.sort_values("stop_over_atr").to_string(index=False))
    print("\n=== 单票候选 ===")
    print(pd.DataFrame(cands).to_string(index=False))
    print("\n=== 全池基准 ===", base)
    print("\n=== 大盘/板块分档 ===")
    for k, v in bins.items():
        print(f"-- {k}"); print(pd.DataFrame(v).to_string(index=False))
    print("\n=== 过滤 ===")
    print(pd.DataFrame(filt_out).to_string(index=False))
    print("\n=== 整合 ===")
    print(pd.DataFrame(integ).to_string(index=False))
    print("\n=== 组合 ===")
    print(pd.DataFrame(g_rows).to_string(index=False))
    print("\n=== 被「大盘前日跌≤-1%」跳过的单 ===")
    print(pd.DataFrame(dropped_tbl).to_string(index=False))
    make_figures(pool, s, diag["days"], liq_df, g_rows, base_ret, base_fill)


if __name__ == "__main__":
    main()
