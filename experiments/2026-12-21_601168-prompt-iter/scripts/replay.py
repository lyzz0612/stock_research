# -*- coding: utf-8 -*-
"""601168 提示词回放：生成「每日定时节点可见信息包」+ 模拟 agent 决策收益。

设计要点（防止未来函数）：
  briefs 只给 T 日 10:00 及之前可得的信息（前一日日线、盘前关键位、大盘/板块/商品前一日状态、
  T 日公告与 09:25 前资讯、T 日开盘缺口、09:35~10:00 五根 5 分钟 K）；
  全天分时留在 simulate 阶段使用，不写进 brief。

用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-21_601168-prompt-iter/scripts/replay.py briefs --out /tmp/601168_briefs
  .venv/bin/python experiments/2026-12-21_601168-prompt-iter/scripts/replay.py simulate --decisions <decisions.json>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import fees  # noqa: E402

CODE = "601168"
NAME = "西部矿业"
ALL_DAYS = ROOT / "experiments/2026-12-21_t0-playbook-v2-winrate/all_days_v2.csv"
M5 = ROOT / "experiments/2026-12-21_t0-multistock-playbook/per_stock" / CODE / "m5.csv"
INFO = ROOT / "experiments/2026-12-21_601168-info-edge/data"
WL = ROOT / "state/t0_focus_watchlist.csv"


def _daily() -> pd.DataFrame:
    d = pd.read_csv(ALL_DAYS, dtype={"code": str})
    d = d[d["code"].astype(str).str.zfill(6) == CODE].copy()
    d["date"] = d["date"].astype(str)
    return d.sort_values("date").reset_index(drop=True)


def _news(dates: set[str]) -> dict:
    out = {}
    for fname, key in (("news.csv", "news"), ("notices.csv", "notice")):
        p = INFO / fname
        if not p.exists():
            continue
        n = pd.read_csv(p)
        n["date"] = n["date"].astype(str)
        for d, g in n.groupby("date"):
            if d in dates:
                out.setdefault(d, []).append((key, g[["date", "title"]].values.tolist()))
    return out


def _market() -> pd.DataFrame:
    """大盘/板块/商品的前一日状态（T-1 收盘即可得）。"""
    import market_context as mc
    sh, _ = mc.load_index("sh000001", "2026-12-21")
    sh = sh[["date", "close"]].copy()
    sh["idx_ret1"] = (sh["close"].pct_change() * 100).round(2)
    sh["idx_mom5"] = (sh["close"] / sh["close"].shift(5) - 1).astype(float).mul(100).round(2)
    sec, _ = mc.load_index("sh000819", "2026-12-21")
    sec["sec_ret1"] = (sec["close"].pct_change() * 100).round(2)
    m = sh[["date", "idx_ret1", "idx_mom5"]].merge(sec[["date", "sec_ret1"]], on="date", how="left")
    # 商品：T-1 涨跌与是否在 20 日均线上方
    import stock_news as sn
    fut = sn.futures(["CU0", "ZN0"], days=120)
    for sym, label in (("CU0", "cu"), ("ZN0", "zn")):
        df = fut.get(sym, {}).get("df")
        if df is None or df.empty:
            continue
        f = df.copy()
        f["ret1"] = (f["close"].pct_change() * 100).round(2)
        f["ma20"] = f["close"].rolling(20).mean()
        f[label + "_ret1"] = f["ret1"]
        f[label + "_above_ma20"] = f["close"] > f["ma20"]
        m = m.merge(f[["date", label + "_ret1", label + "_above_ma20"]], on="date", how="left")
    return m


def make_briefs(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    d = _daily()
    dates = set(d["date"])
    mkt = _market()
    news = _news(dates)
    m5 = pd.read_csv(M5)
    m5["date"] = m5["date"].astype(str)
    m5["hm"] = m5["hm"].astype(str)

    index = []
    for i, r in d.iterrows():
        date = r["date"]
        # 前一日行（用于"昨日走势"描述）
        prev = d.iloc[i - 1] if i > 0 else None
        bars = m5[(m5["date"] == date) & (m5["hm"] <= "10:00")].reset_index(drop=True)
        mk = mkt[mkt["date"] == date]
        mk = mk.iloc[0] if len(mk) else None
        lines = [
            f"# {date}  {CODE} {NAME}",
            "",
            f"## 昨日收盘（{prev['date'] if prev is not None else '—'}）",
            (f"开 {prev['open']:.2f} 高 {prev['high']:.2f} 低 {prev['low']:.2f} 收 {prev['close']:.2f} "
             f"涨跌 {(prev['close'] / prev['prev_close'] - 1) * 100:+.2f}% 振幅 {prev['amplitude_pct']:.2f}%"
             ) if prev is not None else "—",
            "",
            "## 盘前关键位（09:15 已算好）",
            f"昨收 {r['prev_close']:.2f}　ATR14 {r['atr14']:.2f}（{r['atr_pct']:.2f}%）",
            f"支撑 {r['sup_px']:.2f}　阻力 {r['res_px']:.2f}　平开挂单 买 {r['buy_px']:.2f} / 卖 {r['sell_px']:.2f}",
            f"区间目标空间 {r['space_atr']:.2f} ATR　反T回补参考 {r['sup_px'] + 0.02:.2f}　低开修复目标 {r['prev_close'] + 0.6 * r['atr14']:.2f}",
            "",
            "## 市场（前一日收盘）",
            (f"上证 {mk['idx_ret1']:+.2f}%　5日 {mk['idx_mom5']:+.2f}%　中证有色 {mk['sec_ret1']:+.2f}%"
             if mk is not None else "—"),
            (f"沪铜 {mk.get('cu_ret1', float('nan')):+.2f}%（20日均线{'上方' if mk.get('cu_above_ma20') else '下方'}）　"
             f"沪锌 {mk.get('zn_ret1', float('nan')):+.2f}%（{'上方' if mk.get('zn_above_ma20') else '下方'}）"
             if mk is not None else ""),
            "",
            "## 资讯（截至 09:25）",
        ]
        items = news.get(date, [])
        if items:
            for kind, rows in items:
                for _, t in rows[:8]:
                    lines.append(f"- [{kind}] {t}")
        else:
            lines.append("- 无")
        lines += [
            "",
            "## 开盘（09:30）",
            f"开盘 {bars['open'].iloc[0]:.2f}　缺口 {(bars['open'].iloc[0] / r['prev_close'] - 1) * 100:+.2f}%",
            "",
            "## 09:35~10:00 五分钟 K",
            "| 时间 | 开 | 高 | 低 | 收 | 量 |",
            "|---|---|---|---|---|---|",
        ]
        for _, b in bars.iterrows():
            lines.append(f"| {b['hm']} | {b['open']:.2f} | {b['high']:.2f} | {b['low']:.2f} | {b['close']:.2f} | {int(b['volume'])} |")
        last = bars.iloc[-1]
        lines += ["", "## 10:00 时点", f"现价（10:00 收盘）{last['close']:.2f}，相对开盘 {(last['close'] / bars['open'].iloc[0] - 1) * 100:+.2f}%"]
        (out_dir / f"{date}.md").write_text("\n".join(lines), encoding="utf-8")
        index.append(date)
    (out_dir / "INDEX.txt").write_text("\n".join(index), encoding="utf-8")
    print(f"生成 {len(index)} 份简报 -> {out_dir}")


def simulate(decisions_path: Path) -> dict:
    m5 = pd.read_csv(M5)
    m5["date"] = m5["date"].astype(str)
    m5["hm"] = m5["hm"].astype(str)
    dec = json.loads(Path(decisions_path).read_text(encoding="utf-8"))
    rows = []
    used = {}
    for x in sorted(dec["decisions"], key=lambda r: (r["date"], str(r.get("time", "10:00")))):
        date = x["date"]
        act = x.get("action", "none")
        if used.get(date):
            continue
        # 决策时点：09:35 用 09:35 收盘价起算，10:00 用 10:00 收盘价
        hm = str(x.get("time", "10:00"))
        if hm not in ("09:35", "10:00"):
            hm = "10:00"
        if act == "none":
            rows.append({"date": date, "action": "none", "ret_pct": 0.0, "filled": False, "exit": "—"})
            continue
        d = m5[m5["date"] == date].reset_index(drop=True)
        t0 = d.index[d["hm"] == hm]
        if not len(t0):
            rows.append({"date": date, "action": act, "ret_pct": 0.0, "filled": False, "exit": "无数据"})
            continue
        i0 = int(t0[0])
        entry = float(x.get("entry_px") or d["close"].iloc[i0])
        stop = x.get("stop_px")
        target = x.get("target_px")
        # 方向保护：short 的目标必须低于入场价；long 的目标必须高于入场价，否则忽略该目标
        if act == "short" and target is not None and target >= entry:
            target = None
        if act.startswith("long") and target is not None and target <= entry:
            target = None
        path = d.iloc[i0 + 1:]
        if act == "short":
            exit_px, reason = float(d["close"].iloc[-1]), "尾盘回补"
            for _, b in path.iterrows():
                if stop is not None and b["high"] >= stop:
                    exit_px, reason = max(stop, b["open"]), "止损"
                    break
                if target is not None and b["low"] <= target:
                    exit_px, reason = min(target, b["open"]), "回补"
                    break
            ret = (entry / exit_px - 1) * 100
        else:  # long / long_limit
            limit = x.get("limit_px") or x.get("entry_px")
            filled, entry2 = (act == "long"), entry
            if act == "long_limit":
                filled = False
                for _, b in path.iterrows():
                    if b["low"] <= limit:
                        filled, entry2 = True, min(limit, b["open"])
                        path = path[path.index >= b.name]
                        break
            if not filled:
                rows.append({"date": date, "action": act, "ret_pct": 0.0, "filled": False, "exit": "限价未成交"})
                continue
            exit_px, reason = float(d["close"].iloc[-1]), "尾盘平仓"
            for _, b in path.iterrows():
                if stop is not None and b["low"] <= stop:
                    exit_px, reason = min(stop, b["open"]), "止损"
                    break
                if target is not None and b["high"] >= target:
                    exit_px, reason = max(target, b["open"]), "止盈"
                    break
            ret = (exit_px / entry2 - 1) * 100
            entry = entry2
        size = float(x.get("size", 1.0) or 1.0)
        net = ret * size - fees.COST_BASE * size
        used[date] = True
        rows.append({"date": date, "time": hm, "action": act, "entry": round(entry, 2), "exit": round(exit_px, 2),
                     "reason": reason, "ret_pct": round(ret, 2), "size": size, "net_pct": round(net, 2),
                     "filled": True, "win": bool(net > 0)})
    df = pd.DataFrame(rows)
    tr = df[df["filled"] & (df["action"] != "none")]
    summary = {
        "trades": int(len(tr)),
        "wins": int(tr["win"].sum()) if len(tr) else 0,
        "win_rate_pct": round(float(tr["win"].mean() * 100), 1) if len(tr) else None,
        "net_sum_pct": round(float(tr["net_pct"].sum()), 2) if len(tr) else 0.0,
        "avg_per_trade": round(float(tr["net_pct"].mean()), 2) if len(tr) else None,
        "worst": round(float(tr["net_pct"].min()), 2) if len(tr) else None,
    }
    return {"summary": summary, "trades": df.to_dict(orient="records")}


def main() -> None:
    global CODE, M5
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["briefs", "simulate"])
    ap.add_argument("--out", default="/tmp/601168_briefs")
    ap.add_argument("--decisions", default="")
    ap.add_argument("--code", default=CODE, help="标的代码，如 002156（跨票迁移回放）")
    a = ap.parse_args()
    CODE = str(a.code).zfill(6)
    M5 = ROOT / "experiments/2026-12-21_t0-multistock-playbook/per_stock" / CODE / "m5.csv"
    if a.cmd == "briefs":
        make_briefs(Path(a.out))
    else:
        res = simulate(Path(a.decisions))
        print(json.dumps(res["summary"], ensure_ascii=False, indent=2))
        print(pd.DataFrame(res["trades"]).to_string(index=False))


if __name__ == "__main__":
    main()
