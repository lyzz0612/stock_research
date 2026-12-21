# -*- coding: utf-8 -*-
"""画 603799 近 5 日分时 + 日型分流策略买卖点。入库以支持离线复现。

运行（仓库根目录）: .venv/bin/python experiments/2026-12-21_603799-5d-t0-framework/scripts/plot_5d_t0.py
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
           if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))
import plot_utils as pu  # noqa: E402

EXP = ROOT / "experiments/2026-12-21_603799-5d-t0-framework"
res = json.loads((EXP / "results.json").read_text(encoding="utf-8"))
m5 = pd.read_csv(EXP / "603799_m5_sina_2026-11-20_to_2026-12-21.csv")
m5["time"] = pd.to_datetime(m5["time"])
m5["date"] = m5["time"].dt.strftime("%Y-%m-%d")
m5["hm"] = m5["time"].dt.strftime("%H:%M")

plt = pu.setup_matplotlib()
recs = [r for r in res["records"] if r["date"] in res["focus_days"]]
fig, axes = plt.subplots(3, 2, figsize=(13.5, 10.2), sharex=True)
axes = axes.ravel()

for ax, r in zip(axes, recs):
    day, i = r["date"], r["intraday"]
    d = m5[m5["date"] == day].reset_index(drop=True)
    d["vwap"] = ((d["high"] + d["low"] + d["close"]) / 3 * d["volume"]).cumsum() / d["volume"].cumsum()
    x = range(len(d))
    ax.plot(x, d["close"], color=pu.COLORS["price"], lw=1.6, label="价格(5分钟收盘)")
    ax.plot(x, d["vwap"], color=pu.COLORS["vwap"], lw=1.3, label="均价VWAP")
    ax.axhline(i["prev_close"], color=pu.COLORS["prev_close"], ls="--", lw=1.0, label=f"昨收 {i['prev_close']}")
    sup = r["pre_open"]["support_px"]
    rsp = r["pre_open"]["resistance_px"]
    ax.axhline(sup, color=pu.COLORS["buy"], ls=":", lw=1.0, alpha=0.85)
    ax.axhline(rsp, color=pu.COLORS["sell"], ls=":", lw=1.0, alpha=0.85)

    for tag, color, marker, dy in (("entry", pu.COLORS["buy"], "^", 9), ("exit", pu.COLORS["sell"], "v", -15)):
        side = r["strategies"][r["routed"]].get(tag)
        if not side:
            continue
        if tag == "entry":
            price, t = side, r["strategies"][r["routed"]]["entry_time"]
        else:
            price, t = side["price"], side["time"]
        idx = d.index[d["hm"] == t]
        if not len(idx):
            continue
        idx = idx[0]
        ax.scatter([idx], [price], marker=marker, s=70, color=color, zorder=6)
        near_left = idx < len(d) * 0.12
        ax.annotate(f"{'买' if tag == 'entry' else '卖'} {price:.2f}",
                    xy=(idx, price), xytext=(14 if near_left else 0, dy),
                    textcoords="offset points", ha="left" if near_left else "center",
                    fontsize=8.5, color=color, weight="bold")

    ax.set_title(f"{day}  {i['day_type']}  缺口 {i['gap_pct']:+.2f}%  "
                 f"{r['routed'].split('_')[0]} {r['routed_ret_pct']:+.2f}%\n"
                 f"支撑 {sup:.2f} / 阻力 {rsp:.2f}", fontsize=9.5, pad=6, linespacing=1.5)
    pu.style_axes(ax)
    ticks = [d.index[d["hm"] == t][0] for t in ("09:35", "10:30", "11:30", "13:30", "14:30", "15:00")
             if len(d.index[d["hm"] == t])]
    ax.set_xticks(ticks)
    ax.set_xticklabels(["09:35", "10:30", "11:30", "13:30", "14:30", "15:00"][:len(ticks)], fontsize=8.5)
    ax.set_ylim(min(d["low"].min(), i["vwap"], sup) - 0.06, max(d["high"].max(), i["vwap"], rsp) + 0.10)

handles, labels = axes[0].get_legend_handles_labels()
axes[len(recs)].axis("on")
axes[len(recs)].axis("off")
axes[len(recs)].legend(handles, labels, loc="center", fontsize=10, frameon=False,
                       title="图例", title_fontsize=10)
for ax in axes[len(recs) + 1:]:
    ax.axis("off")
fig.suptitle("603799 华友钴业 近 5 日分时与日型分流 T0 买卖点（5 分钟收盘价，未计费用）",
             fontsize=13, y=0.995)
fig.text(0.5, 0.005,
         "蓝=5分钟收盘  金=当日均价VWAP  灰虚线=昨收  红点线=盘前支撑  绿点线=盘前阻力  "
         "▲=买入  ▼=卖出（按 10:00 前缺口/开盘价确认后执行）",
         ha="center", fontsize=9, color=pu.COLORS["muted"])
fig.tight_layout(rect=(0, 0.02, 1, 0.97))
out = pu.save_figure(fig, EXP / "figures/603799_5d_t0_routed.png", dpi=170)
print("saved", out)
