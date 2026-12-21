# -*- coding: utf-8 -*-
"""601168 西部矿业：消息面数据落盘 + 事件-交易对照图。

离线可复现（数据抓取需联网，缓存后可离线重画）：
  资讯/公告/股吧  → data/*.csv
  日线            → data/a_sh601168_daily_qfq_*.csv（仓库既有缓存）
  逐笔交易        → experiments/2026-12-21_t0-90pct-plan/trades_detail.csv

用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-21_601168-info-edge/scripts/build_info_bundle.py
  .venv/bin/python experiments/2026-12-21_601168-info-edge/scripts/build_info_bundle.py --no-fetch   # 只用已落盘数据重画
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import stock_news  # noqa: E402

OUT = ROOT / "experiments/2026-12-21_601168-info-edge"
DATA = OUT / "data"
CODE = "601168"

# 人工标注的关键事件（agent 阅读原文后整理，用于图上标注）
EVENTS = [
    ("2026-11-23", "股东户数 130,411"),
    ("2026-11-27", "单日 +5.64%，易方达重仓"),
    ("2026-12-01", "股东户数 130,966"),
    ("2026-12-04", "玉龙三期扩至 3000 万吨（盘中 12:09）"),
    ("2026-12-08", "融资余额占流通市值 3.55%（<30% 分位）"),
    ("2026-12-15", "玉龙三期 2027 投产、18 万吨/年"),
    ("2026-12-16", "茶亭铜矿取得采矿证（盘后）"),
    ("2026-12-18", "调研：景顺长城、长江证券"),
    ("2026-12-21", "股东户数 131,302（连增）"),
]


def fetch_and_save() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    res = stock_news.build(CODE, pages=6, days=150, only=["news", "notice", "guba"],
                           fut_syms=["CU0", "ZN0"], fut_days=420)
    pd.DataFrame(res["news"]).to_csv(DATA / "news.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(res["notice"]).to_csv(DATA / "notices.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(res["guba"]).to_csv(DATA / "guba.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(res["futures"]).to_csv(DATA / "futures.csv", index=False, encoding="utf-8-sig")
    print(f"落盘：news {len(res['news'])} / notices {len(res['notice'])} / guba {len(res['guba'])}")


def load_daily() -> pd.DataFrame:
    f = sorted(ROOT.glob("data/a_sh601168_daily_qfq_*.csv"))[0]
    d = pd.read_csv(f)
    d["date"] = d["date"].astype(str).str[:10]
    return d.sort_values("date").reset_index(drop=True)


def load_trades() -> pd.DataFrame:
    f = ROOT / "experiments/2026-12-21_t0-90pct-plan/trades_detail.csv"
    t = pd.read_csv(f, dtype={"code": str})
    return t[t["code"] == CODE].sort_values("date").reset_index(drop=True)


def make_figure() -> None:
    import plot_utils as pu
    plt = pu.setup_matplotlib()
    C = pu.COLORS
    d = load_daily().tail(45).reset_index(drop=True)
    tr = load_trades()
    news = pd.read_csv(DATA / "news.csv") if (DATA / "news.csv").exists() else pd.DataFrame()

    fig, ax = plt.subplots(figsize=(13.2, 5.6))
    ax.plot(range(len(d)), d["close"], color=C["price"], lw=1.6, label="601168 收盘（前复权）")
    ax.fill_between(range(len(d)), d["close"], d["close"].min(), color=C["price"], alpha=0.08)

    idx = {x: i for i, x in enumerate(d["date"])}
    for date, label in EVENTS:
        if date not in idx:
            continue
        i = idx[date]
        ax.axvline(i, color=C["muted"], ls=":", lw=1, alpha=0.8)
        ax.annotate(label, (i, d["close"].max() * 0.995), rotation=90, fontsize=7.5,
                    color=C["text"], va="top", ha="right")

    for _, r in tr.iterrows():
        if r["date"] not in idx:
            continue
        i = idx[r["date"]]
        y = d["close"].iloc[i]
        color = C["up"] if r["win"] else C["down"]
        ax.scatter(i, y, s=70, color=color, zorder=5, edgecolor="white", linewidth=0.8)
        ax.annotate(f"{r['ret']:+.2f}%", (i, y), textcoords="offset points", xytext=(0, -16),
                    ha="center", fontsize=8, color=color)

    ax.set_xticks(range(0, len(d), 3), [x[5:] for x in d["date"][::3]], rotation=45, fontsize=8)
    ax.set_ylabel("股价（元）")
    ax.set_title("601168 西部矿业：9 笔 T0 交易（圆点）与消息面事件（虚线）——红=扣费后盈利，绿=亏损",
                 fontsize=11.5)
    ax.legend(loc="upper left", fontsize=8.5)
    pu.style_axes(ax)
    fig.tight_layout()
    (OUT / "figures").mkdir(exist_ok=True)
    pu.save_figure(fig, OUT / "figures" / "fig1_events_vs_trades.png")
    plt.close(fig)

    # 图2：公告/资讯的周密度（事件密度）
    if not news.empty:
        news["date"] = pd.to_datetime(news["date"])
        w = news.set_index("date").resample("W").size()
        w = w[w.index >= pd.Timestamp(d["date"].iloc[0])]
        fig, ax = plt.subplots(figsize=(11, 3.4))
        ax.bar(range(len(w)), w.values, color=C["price"], width=0.6)
        ax.set_xticks(range(len(w)), [x.strftime("%m-%d") for x in w.index], rotation=45, fontsize=8)
        ax.set_ylabel("资讯条数 / 周")
        ax.set_title("601168 每周被报道次数：12-15~12-18 是全年最密集的一周（采矿证 + 调研）", fontsize=11)
        pu.style_axes(ax)
        fig.tight_layout()
        pu.save_figure(fig, OUT / "figures" / "fig2_news_density.png")
        plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true", help="跳过抓取，只用已落盘数据画图")
    a = ap.parse_args()
    if not a.no_fetch:
        fetch_and_save()
    make_figure()
    print("完成：figures/fig1_events_vs_trades.png, fig2_news_density.png")


if __name__ == "__main__":
    main()
