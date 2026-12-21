# -*- coding: utf-8 -*-
"""T0 低频模式回测：把「每天 9 笔」压到「每天 1~3 笔」，量化频率与胜率/收益的取舍。

三种可执行形态（对应不同盯盘强度）：
  AUTO  纯挂单：只用区间正T（支撑-0.03 买 / 阻力-0.03 卖 + 止损），开盘前挂好、不盯盘
  PULL  低开修复：只看低开日 09:35~10:00 是否收回开盘价（需盯 30 分钟）
  MIX   混合（v2-A 定稿规则），按优先级累计到 N 笔为止

离线可复现：只读 experiments/2026-12-21_t0-playbook-v2-winrate/all_days_v2.csv
用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-21_t0-lowfreq-mode/scripts/lowfreq.py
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

OUT = ROOT / "experiments/2026-12-21_t0-lowfreq-mode"
V2 = ROOT / "experiments/2026-12-21_t0-playbook-v2-winrate/all_days_v2.csv"
WL = ROOT / "state" / "t0_focus_watchlist.csv"
MIN_SPACE = 0.5          # 区间正T 目标空间门槛（ATR）
CAPS = [1, 2, 3, 5, 99]  # 每日成交上限（99 = 不限制）


def load() -> pd.DataFrame:
    df = pd.read_csv(V2, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    df["date"] = df["date"].astype(str)
    wl = pd.read_csv(WL, encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    rank = dict(zip(wl["code"], wl["priority"]))
    df["prio"] = df["code"].map(rank).fillna(99).astype(int)
    return df


def series(df: pd.DataFrame, mode: str) -> tuple[pd.Series, pd.Series]:
    """返回 (逐日收益, 是否成交)，按模式选边。"""
    gap = df["gap_pct"].astype(float)
    a, fa = df["ret_A"].astype(float), df["fill_A"].fillna(False).astype(bool)
    c, fc = df["ret_C"].astype(float), df["fill_C"].fillna(False).astype(bool)
    b, fb = df["ret_B3"].astype(float), df["fill_B3"].fillna(False).astype(bool)
    space_ok = df["space_atr"].astype(float) >= MIN_SPACE
    if mode == "AUTO":
        ret = a.where(space_ok, 0.0)
        fill = fa & space_ok
        return ret, fill
    if mode == "PULL":
        ret = c.where(gap <= -0.5, 0.0)
        fill = fc & (gap <= -0.5)
        return ret, fill
    # MIX：v2-A 全规则
    ret, fill = V.compose(df, c_mode="base", low_keep="pool_nomild", b_keep="nofade",
                          flat_keep=0.5, upa_keep=0.5)
    return ret.astype(float), fill.astype(bool)


def cap_intraday(df: pd.DataFrame, ret: pd.Series, fill: pd.Series, n: int) -> tuple[pd.Series, pd.Series]:
    """每日按优先级（watchlist 顺序）累计到 n 笔成交为止，其余当日不做。"""
    keep = pd.Series(False, index=df.index)
    if n >= 99:
        return ret, fill
    order = df["prio"].to_numpy()
    dates = df["date"].to_numpy()
    filled = fill.to_numpy()
    for d in pd.unique(dates):
        idx = np.where(dates == d)[0]
        idx = idx[np.argsort(order[idx])]
        cnt = 0
        for i in idx:
            if filled[i] and cnt < n:
                keep.iloc[i] = True
                cnt += 1
    return ret.where(keep, 0.0), fill & keep


def summarize(df: pd.DataFrame, ret: pd.Series, fill: pd.Series) -> dict:
    v = ret[fill]
    daily = ret.groupby(df["date"]).sum()
    n_days = df["date"].nunique()
    net = float(ret.sum() - fees.COST_BASE * fill.sum())
    return {
        "trades": int(fill.sum()),
        "trades_per_day": round(float(fill.sum()) / n_days, 2),
        "win_rate_pct": round(float((v > fees.COST_BASE).mean() * 100), 1) if len(v) else None,
        "mean_pct": round(float(v.mean()), 2) if len(v) else None,
        "net_sum_pct": round(net, 2),
        "per_day_pct": round(net / n_days, 3),
        "per_stock_net_pct": round(net / df["code"].nunique(), 2),
        "worst_day_pct": round(float(daily.min()), 2),
        "best_day_pct": round(float(daily.max()), 2),
        "loss_sum_pct": round(float(v[v <= fees.COST_BASE].sum()), 2),
        "max_drawdown_pct": round(float((daily.cumsum() - daily.cumsum().cummax()).min()), 2),
    }


def make_figures(rows: pd.DataFrame) -> None:
    import plot_utils as pu
    plt = pu.setup_matplotlib()
    C = pu.COLORS
    fig_dir = OUT / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    fig, axes = plt.subplots(1, 3, figsize=(13.6, 4.2))
    for mode, color in (("AUTO", C["price"]), ("PULL", C["up"]), ("MIX", C["muted"])):
        s = rows[(rows["mode"] == mode) & (rows["cap"] < 99)].sort_values("cap")
        if s.empty:
            continue
        axes[0].plot(s["trades_per_day"], s["win_rate_pct"], "o-", color=color, label=mode)
        axes[1].plot(s["trades_per_day"], s["net_sum_pct"], "o-", color=color, label=mode)
        axes[2].plot(s["trades_per_day"], s["max_drawdown_pct"], "o-", color=color, label=mode)
    axes[0].set_ylabel("扣费后胜率（%）")
    axes[1].set_ylabel("21 日扣费后累计（%）")
    axes[2].set_ylabel("最大回撤（%）")
    for ax in axes:
        ax.set_xlabel("日均成交笔数")
        pu.style_axes(ax)
    axes[0].legend(fontsize=8)
    fig.suptitle("一日几笔最划算：笔数越少胜率越高，但累计收益先升后降", fontsize=12.5)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig1_freq_tradeoff.png")
    plt.close(fig)

    # 图2：MIX 模式不同上限下的累计曲线
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for cap, color in ((1, C["up"]), (2, C["price"]), (3, C["down"]), (99, C["muted"])):
        r = rows[(rows["mode"] == "MIX") & (rows["cap"] == cap)]
        if r.empty:
            continue
        ax.plot(range(len(r["cum"].iloc[0])), np.cumsum(r["cum"].iloc[0]),
                label=f"每天最多 {cap if cap < 99 else '∞'} 笔", color=color, lw=1.8)
    ax.set_xlabel("交易日序号（2026-11-23 ~ 12-21）")
    ax.set_ylabel("扣费后累计收益（%）")
    ax.set_xticks(range(0, 21, 3))
    ax.set_title("每日笔数上限不同时的累计曲线（13 只等权合计）", fontsize=11)
    ax.legend(fontsize=9)
    pu.style_axes(ax)
    fig.tight_layout()
    pu.save_figure(fig, fig_dir / "fig2_cap_curves.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "scripts").mkdir(exist_ok=True)
    df = load()
    rows, curves = [], []
    for mode in ("AUTO", "PULL", "MIX"):
        ret, fill = series(df, mode)
        for cap in CAPS:
            r2, f2 = cap_intraday(df, ret, fill, cap)
            s = summarize(df, r2, f2)
            s.update({"mode": mode, "cap": cap})
            rows.append(s)
            curves.append({"mode": mode, "cap": cap,
                           "cum": [round(float(x), 2) for x in r2.groupby(df["date"]).sum().reindex(sorted(df["date"].unique())).fillna(0)]})
    rows = pd.DataFrame(rows)
    cum_map = {(c["mode"], c["cap"]): c["cum"] for c in curves}
    rows["cum"] = [cum_map.get((m, c)) for m, c in zip(rows["mode"], rows["cap"])]
    rows.drop(columns="cum").to_csv(OUT / "lowfreq_grid.csv", index=False, encoding="utf-8-sig")
    (OUT / "results.json").write_text(json.dumps({
        "meta": {"source": str(V2), "days": int(df["date"].nunique()), "codes": int(df["code"].nunique()),
                 "fee_pct": fees.COST_BASE, "min_space_atr": MIN_SPACE, "caps": CAPS},
        "grid": rows.drop(columns="cum").to_dict(orient="records"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        make_figures(rows)
    except Exception as exc:
        print(f"[warn] 画图失败: {type(exc).__name__}: {exc}")

    show = ["mode", "cap", "trades", "trades_per_day", "win_rate_pct", "mean_pct", "net_sum_pct",
            "per_day_pct", "worst_day_pct", "max_drawdown_pct"]
    print(rows[show].to_string(index=False))


if __name__ == "__main__":
    main()
