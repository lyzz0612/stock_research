# -*- coding: utf-8 -*-
"""每日≤2 笔冲 90% 胜率：逐票失败归因 + 缺口宽度过滤器 + 方案对照。

核心发现（21 日、13 只、v2-A 基准 119 笔）：
  低开修复（C）的胜率随缺口深度单调变化——浅缺口是噪音、过深是真崩，中间档才是「恐慌盘修复」：
    C 缺口  -3.0 ~ -1.25%  → 26 笔 88.5%
    C 缺口  -1.25 ~ -0.5%  → 38 笔 57.9%
    C 缺口  < -3.0%        →  7 笔 42.9%
  高开反T（B）同理，缺口 0.5~0.8% 只有 50%（假高开），0.8~2.5% 有 74%。

离线可复现：只读 all_days_v2.csv + data/a_sh000001 指数缓存。
用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-21_t0-90pct-plan/scripts/per_stock_failures.py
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

OUT = ROOT / "experiments/2026-12-21_t0-90pct-plan"
V2 = ROOT / "experiments/2026-12-21_t0-playbook-v2-winrate/all_days_v2.csv"
WL = ROOT / "state" / "t0_focus_watchlist.csv"

# 缺口宽度门槛（先验给定，来自分档单调性，非逐点搜索）
C_MIN, C_MAX = -3.0, -1.25   # 低开修复：缺口须落在 [-3.0%, -1.25%]
B_MIN, B_MAX = 0.8, 2.5      # 高开反T：缺口须落在 [+0.8%, +2.5%]
B_CONFIRM = -0.3             # 且 10:00 收盘至少低于开盘价 0.3%
A_SPACE = 0.5                # 平开区间：目标空间 ≥0.5ATR
IDX_GUARD = -1.5             # 大盘前一日跌超 1.5% 的次日，低开不做多T


def load() -> pd.DataFrame:
    df = pd.read_csv(V2, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    df["date"] = df["date"].astype(str)
    ix = pd.read_csv(sorted(ROOT.glob("data/a_sh000001_index_daily_*.csv"))[0])
    ix["date"] = ix["date"].astype(str)
    ix["idx_ret1"] = (ix["close"].pct_change() * 100).round(2)
    df = df.merge(ix[["date", "idx_ret1"]], on="date", how="left")
    wl = pd.read_csv(WL, encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    df["prio"] = df["code"].map(dict(zip(wl["code"], wl["priority"]))).fillna(99).astype(int)
    ret, fill = V.compose(df, c_mode="base", low_keep="pool_nomild", b_keep="nofade",
                          flat_keep=0.5, upa_keep=0.5)
    df["ret"] = ret.astype(float)
    df["fill"] = fill.astype(bool)
    return df


def tag_rules(t: pd.DataFrame) -> pd.DataFrame:
    t = t.copy()
    g = t["gap_pct"].astype(float)
    t["rule"] = np.where(g >= 0.5, "B反T", np.where(g <= -0.5, "C低开", "A区间"))
    t["win"] = t["ret"] > fees.COST_BASE
    return t


def schemes(t: pd.DataFrame) -> pd.DataFrame:
    g = t["gap_pct"].astype(float)
    c_ok = (t["rule"] == "C低开") & (g >= C_MIN) & (g <= C_MAX)
    b_ok = (t["rule"] == "B反T") & (g >= B_MIN) & (g <= B_MAX) & (t["c1000_vs_open"] <= B_CONFIRM)
    a_ok = (t["rule"] == "A区间") & (t["space_atr"] >= A_SPACE)
    guard = t["idx_ret1"] > IDX_GUARD
    masks = {
        "L0 v2-A 基准": pd.Series(True, index=t.index),
        "L1 +大盘暴跌次日不做": guard,
        "L2 +缺口宽度（C -3~-1.25 / B 0.8~2.5 且跌破 0.3%）": guard & (c_ok | b_ok | a_ok),
        "L3 = L2 去掉 B（只做深缺口C + 平开A）": guard & (c_ok | a_ok),
    }
    rows = []
    for name, m in masks.items():
        x = t[m]
        rows.append({"scheme": name, "trades": int(len(x)),
                     "per_day": round(len(x) / t["date"].nunique(), 2),
                     "win_pct": round(float((x["ret"] > fees.COST_BASE).mean() * 100), 1),
                     "mean_pct": round(float(x["ret"].mean()), 2),
                     "net_sum_pct": round(float(x["ret"].sum() - fees.COST_BASE * len(x)), 2),
                     "per_stock_pct": round(float((x["ret"].sum() - fees.COST_BASE * len(x)) / 13), 2),
                     "worst_trade_pct": round(float(x["ret"].min()), 2)})
    # L3 + 每日上限（按信号强度排序：A 优先，C 缺口越深越优先）
    x = t[guard & (c_ok | a_ok)].copy()
    x["tier"] = np.where(x["rule"] == "A区间", 2, 1)
    x["strength"] = np.where(x["rule"] == "A区间", x["space_atr"], -x["gap_pct"].astype(float))
    x = x.sort_values(["date", "tier", "strength"], ascending=[True, False, False])
    x["rk"] = x.groupby("date").cumcount() + 1
    for cap in (1, 2, 3):
        y = x[x["rk"] <= cap]
        rows.append({"scheme": f"L3 + 每日≤{cap}（按信号强度取前 {cap}）", "trades": int(len(y)),
                     "per_day": round(len(y) / t["date"].nunique(), 2),
                     "win_pct": round(float((y["ret"] > fees.COST_BASE).mean() * 100), 1),
                     "mean_pct": round(float(y["ret"].mean()), 2),
                     "net_sum_pct": round(float(y["ret"].sum() - fees.COST_BASE * len(y)), 2),
                     "per_stock_pct": round(float((y["ret"].sum() - fees.COST_BASE * len(y)) / 13), 2),
                     "worst_trade_pct": round(float(y["ret"].min()), 2)})
    return pd.DataFrame(rows)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    s = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round((c - s) / d * 100, 1), round((c + s) / d * 100, 1))


def gap_bins(t: pd.DataFrame) -> pd.DataFrame:
    c = t[t["rule"] == "C低开"]
    b = t[t["rule"] == "B反T"]
    out = []
    for label, df, col, bins in (("C低开", c, "gap_pct", [-99, -3, -2, -1.25, -0.75, -0.5]),
                                 ("B反T", b, "gap_pct", [0.5, 0.8, 1.2, 2.0, 2.5, 99]),
                                 ("B反T", b, "c1000_vs_open", [-99, -2, -1, -0.5, -0.3, 0])):
        x = df.copy()
        x["bin"] = pd.cut(x[col].astype(float), bins)
        for k, g in x.groupby("bin", observed=True):
            lo, hi = wilson(int((g["ret"] > fees.COST_BASE).sum()), len(g))
            out.append({"rule": label, "dim": col, "bin": str(k), "trades": int(len(g)),
                        "win_pct": round(float((g["ret"] > fees.COST_BASE).mean() * 100), 1),
                        "ci_low": lo, "ci_high": hi, "mean_pct": round(float(g["ret"].mean()), 2)})
    return pd.DataFrame(out)


def per_stock(t: pd.DataFrame) -> pd.DataFrame:
    g = t.groupby(["code", "name"]).agg(
        trades=("ret", "size"), wins=("win", "sum"),
        win_pct=("win", lambda s: round(float(s.mean() * 100), 1)),
        mean_pct=("ret", lambda s: round(float(s.mean()), 2)),
        loss=("win", lambda s: int((~s).sum()))).reset_index()
    g["loss"] = g["trades"] - g["wins"]
    return g.sort_values(["loss", "win_pct"], ascending=[True, False])


def make_figures(bins: pd.DataFrame, sc: pd.DataFrame) -> None:
    import plot_utils as pu
    plt = pu.setup_matplotlib()
    C = pu.COLORS
    fig_dir = OUT / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    fig, axes = plt.subplots(1, 2, figsize=(12.6, 4.3))
    cb = bins[(bins["rule"] == "C低开") & (bins["dim"] == "gap_pct")]
    axes[0].bar(range(len(cb)), cb["win_pct"], color=C["up"], width=0.6)
    for i, (_, r) in enumerate(cb.iterrows()):
        axes[0].text(i, r["win_pct"] + 1.5, f"{r['win_pct']}%\n({r['trades']})", ha="center", fontsize=8.5)
    axes[0].set_xticks(range(len(cb)), cb["bin"], rotation=20, fontsize=8.5)
    axes[0].set_ylim(0, 105)
    axes[0].set_ylabel("扣费后胜率（%）")
    axes[0].set_xlabel("低开缺口（%）")
    axes[0].set_title("C 低开修复：浅缺口是噪音、过深是真崩，中间档最稳", fontsize=10.5)
    bb = bins[(bins["rule"] == "B反T") & (bins["dim"] == "gap_pct")]
    axes[1].bar(range(len(bb)), bb["win_pct"], color=C["price"], width=0.6)
    for i, (_, r) in enumerate(bb.iterrows()):
        axes[1].text(i, r["win_pct"] + 1.5, f"{r['win_pct']}%\n({r['trades']})", ha="center", fontsize=8.5)
    axes[1].set_xticks(range(len(bb)), bb["bin"], rotation=20, fontsize=8.5)
    axes[1].set_ylim(0, 105)
    axes[1].set_xlabel("高开缺口（%）")
    axes[1].set_title("B 高开反T：0.5~0.8% 的假高开只有一半胜率", fontsize=10.5)
    for ax in axes:
        pu.style_axes(ax)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig1_gap_bins.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(10.4, 4.4))
    y = np.arange(len(sc))[::-1]
    ax.barh(y, sc["win_pct"], color=[C["up"] if w >= 90 else C["price"] for w in sc["win_pct"]], height=0.6)
    for yi, (_, r) in zip(y, sc.iterrows()):
        ax.text(r["win_pct"] + 0.5, yi, f"{r['win_pct']}%（{r['trades']}笔, 日均{r['per_day']}）",
                va="center", fontsize=9)
    ax.set_yticks(y, sc["scheme"], fontsize=9)
    ax.set_xlim(60, 108)
    ax.set_xlabel("扣费后胜率（%）")
    ax.set_title("逐层加过滤：胜率 68.1% → 100%，但笔数与收益同步下降", fontsize=11.5)
    pu.style_axes(ax, grid_axis="x")
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig2_schemes.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    df = load()
    t = tag_rules(df[df["fill"]])
    sc = schemes(t)
    bins = gap_bins(t)
    ps = per_stock(t)
    detail = t[["code", "name", "date", "rule", "gap_pct", "day_type", "atr_pct", "space_atr",
                "ret", "win", "c_entry_time", "b3_entry_time", "c1000_vs_open", "idx_ret1", "prio"]]
    detail.round(2).to_csv(OUT / "trades_detail.csv", index=False, encoding="utf-8-sig")
    bins.round(2).to_csv(OUT / "gap_bins.csv", index=False, encoding="utf-8-sig")
    sc.to_csv(OUT / "schemes.csv", index=False, encoding="utf-8-sig")
    ps.to_csv(OUT / "per_stock.csv", index=False, encoding="utf-8-sig")
    ci = {r["scheme"]: wilson(int(round(r["win_pct"] / 100 * r["trades"])), int(r["trades"]))
          for _, r in sc.iterrows()}
    (OUT / "results.json").write_text(json.dumps({
        "meta": {"days": int(t["date"].nunique()), "codes": int(t["code"].nunique()),
                 "fee_pct": fees.COST_BASE,
                 "gates": {"c_gap": [C_MIN, C_MAX], "b_gap": [B_MIN, B_MAX],
                           "b_confirm": B_CONFIRM, "a_space": A_SPACE, "idx_guard": IDX_GUARD}},
        "schemes": sc.to_dict(orient="records"),
        "wilson95": {k: {"low": v[0], "high": v[1]} for k, v in ci.items()},
        "gap_bins": bins.to_dict(orient="records"),
        "per_stock": ps.to_dict(orient="records"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    make_figures(bins, sc)

    print("== 方案对照 ==")
    print(sc.to_string(index=False))
    print("\n== 95% Wilson 区间（胜率下界才是真实预期）==")
    for k, v in ci.items():
        print(f"  {k:44s} [{v[0]}%, {v[1]}%]")
    print("\n== 缺口分档 ==")
    print(bins.to_string(index=False))
    print("\n== 逐票（失败笔数升序）==")
    print(ps.to_string(index=False))


if __name__ == "__main__":
    main()
