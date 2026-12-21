# -*- coding: utf-8 -*-
"""为本实验生成 4 张图（fig1~fig4）。入库以支持离线复现。

运行（仓库根目录）: .venv/bin/python experiments/2026-12-21_t0-multistock-playbook/scripts/plot_t0_multi.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
           if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))
import plot_utils as pu

EXP = ROOT / "experiments/2026-12-21_t0-multistock-playbook"
FIG = EXP / "figures"
plt = pu.setup_matplotlib()
C = pu.COLORS

df = pd.read_csv(EXP / "all_days.csv", dtype={"code": str})
S = json.loads((EXP / "summary.json").read_text(encoding="utf-8"))

# ---------------- fig1: 分股票累计收益
sc = S["scenarios"]["final"]["by_stock"]
stocks = list(sc["A_区间正T"].keys())
codes = [s.split()[0] for s in stocks]
names = [s.split()[1] for s in stocks]
a_val = [sc["A_区间正T"][s]["sum_pct"] for s in stocks]
r_val = [sc["routed(基准分流)"][s]["sum_pct"] for s in stocks]
b_val = [sc["b1000(10:00确认反T)"][s]["sum_pct"] for s in stocks]

fig, ax = plt.subplots(figsize=(11, 4.6))
x = np.arange(len(stocks))
w = 0.27
ax.bar(x - w, a_val, w, label="A 区间正T（只做区间）", color="#b0bec5")
ax.bar(x, r_val, w, label="基准分流（首根跌破即反T）", color="#7aa6d6")
ax.bar(x + w, b_val, w, label="最终：10:00 确认反T + 高开未破改区间", color=C["up"])
ax.axhline(0, color="#666", lw=0.8)
ax.set_xticks(x)
ax.set_xticklabels([f"{c}\n{n}" for c, n in zip(codes, names)], fontsize=8.5)
ax.set_ylabel("21 日累计收益（%，等量仓位、未扣费）")
ax.set_title("13 只重点关注股：三种做法 21 个交易日累计收益对照（2026-11-21 ~ 12-21）", fontsize=11.5)
ax.legend(fontsize=9, frameon=False, ncol=3, loc="upper left")
pu.style_axes(ax)
pu.save_figure(fig, FIG / "fig1_stock_return.png")
plt.close(fig)

# ---------------- fig2: 规则 × 日型 热力图（单笔均值 %）
rules = ["A_区间正T", "B_高开反T", "C_低开修复", "routed(基准分流)", "b1000A(高开未破改区间)"]
types = ["低开修复", "低开续跌", "平开宽幅", "窄幅震荡", "高开回落", "高开续涨"]
mat = np.full((len(rules), len(types)), np.nan)
cnt = np.zeros_like(mat)
for i, r in enumerate(rules):
    for j, t in enumerate(types):
        if r in ("A_区间正T", "B_高开反T", "C_低开修复"):
            sub = df[(df.day_type == t)]
            col = {"A_区间正T": ("ret_A", "fill_A"), "B_高开反T": ("ret_B", "fill_B"),
                   "C_低开修复": ("ret_C", "fill_C")}[r]
            f = sub[sub[col[1]]][col[0]]
            if len(f):
                mat[i, j], cnt[i, j] = f.mean(), len(f)
        else:
            d = S["scenarios"]["final"]["by_day_type"][r].get(t)
            if d and d["trades"]:
                mat[i, j], cnt[i, j] = d["mean_trade_pct"], d["trades"]

fig, ax = plt.subplots(figsize=(9.6, 4.2))
im = ax.imshow(mat, cmap="RdYlGn", vmin=-1.2, vmax=1.8, aspect="auto")
ax.set_xticks(range(len(types)))
ax.set_xticklabels(types, fontsize=9)
ax.set_yticks(range(len(rules)))
ax.set_yticklabels(["A 区间正T", "B 高开反T", "C 低开修复", "基准分流", "定稿（10:00确认+未破改区间）"], fontsize=9)
for i in range(len(rules)):
    for j in range(len(types)):
        if np.isnan(mat[i, j]):
            ax.text(j, i, "—", ha="center", va="center", color="#888", fontsize=9)
        else:
            ax.text(j, i, f"{mat[i, j]:+.2f}%\n({int(cnt[i, j])}笔)", ha="center", va="center",
                    fontsize=8, color="#222")
ax.set_title("规则 × 日型的单笔平均收益（13 只 × 21 日；括号为成交笔数）", fontsize=11)
fig.colorbar(im, ax=ax, shrink=0.8, label="单笔均值 %")
pu.save_figure(fig, FIG / "fig2_daytype_heatmap.png")
plt.close(fig)

# ---------------- fig3: 参数敏感性
ss = S["scenarios"]
groups = {
    "缺口阈值 ±%": [("gap0.3", 0.3), ("gap0.4", 0.4), ("final", 0.5), ("gap0.8", 0.8)],
    "止损 ATR 倍数": [("stop0.25", 0.25), ("stop0.30", 0.30), ("final", 0.35), ("stop0.45", 0.45), ("stop0.50", 0.50)],
    "低开修复目标 ATR 倍数": [("target0.4", 0.4), ("target0.5(旧口径)", 0.5), ("final", 0.6), ("target0.7", 0.7), ("target0.8", 0.8)],
}
fig, axes = plt.subplots(1, 3, figsize=(12.4, 3.6), sharey=True)
for ax, (title, items) in zip(axes, groups.items()):
    xs = [v for _, v in items]
    r = [ss[t]["pooled"]["routed(基准分流)"]["sum_pct"] for t, _ in items]
    b = [ss[t]["pooled"]["b1000A(高开未破改区间)"]["sum_pct"] for t, _ in items]
    ax.plot(xs, r, "o-", color="#7aa6d6", label="基准分流")
    ax.plot(xs, b, "s-", color=C["up"], label="定稿规则（10:00确认）")
    ax.set_title(title, fontsize=10)
    ax.set_xlabel("参数取值")
    pu.style_axes(ax)
axes[0].set_ylabel("13 只 × 21 日累计收益（%）")
axes[0].legend(fontsize=8.5, frameon=False)
fig.suptitle("参数敏感性：定稿规则在参数扰动下保持稳定，基准分流明显更低", fontsize=11.5)
pu.save_figure(fig, FIG / "fig3_sensitivity.png")
plt.close(fig)

# ---------------- fig4: 组合累计曲线（每日 13 只平均）
piv = df.pivot_table(index="date", columns="code", values=["ret_routed", "ret_b1000"])
dates = sorted(df.date.unique())
r_avg = df.groupby("date")["ret_routed"].mean().reindex(dates)
b_avg = df.groupby("date")["ret_b1000"].mean().reindex(dates)
fig, ax = plt.subplots(figsize=(10.6, 3.8))
ax.plot(range(len(dates)), r_avg.cumsum(), "-o", ms=3, color="#7aa6d6", label="基准分流（首根跌破即反T）")
ax.plot(range(len(dates)), b_avg.cumsum(), "-s", ms=3, color=C["up"], label="定稿（10:00 确认反T + 高开未破改区间）")
ax.set_xticks(range(len(dates))[::2])
ax.set_xticklabels([d[5:] for d in dates][::2], fontsize=8, rotation=0)
ax.set_ylabel("组合累计收益（%，13 只等权平均）")
ax.set_title("按日累计曲线：21 个交易日、13 只重点关注股（未扣费）", fontsize=11)
ax.legend(fontsize=9, frameon=False, loc="upper left")
pu.style_axes(ax)
pu.save_figure(fig, FIG / "fig4_cum_path.png")
plt.close(fig)

print("figures:", *[p.name for p in sorted(FIG.glob('*.png'))])
