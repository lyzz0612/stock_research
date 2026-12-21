# -*- coding: utf-8 -*-
"""为「定时节点提示词回放」生成逐日信息包（严格截断，不含未来数据）。

每个交易日一份 md，分三段：
  【盘前 09:15】昨日日线 / 关键位 / 前一日上证与板块 / 09:25 前资讯
  【09:35 时点】09:30~09:35 这一根 5 分钟 K
  【10:00 时点新增】09:40~10:00 四根 5 分钟 K
用法：
  .venv/bin/python experiments/2026-12-21_prompt-transfer/scripts/make_briefs.py --code 002156 --sector sh000993
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import stock_news  # noqa: E402

M5 = "experiments/2026-12-21_t0-multistock-playbook/per_stock/{code}/m5.csv"


def daily(code: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_*{code}_daily_*.csv"))[0]
    df = pd.read_csv(f)
    df["date"] = df["date"].astype(str)
    return df.sort_values("date").reset_index(drop=True)


def idx_daily(sym: str) -> pd.DataFrame:
    f = sorted(ROOT.glob(f"data/a_{sym}_index_daily_*.csv"))[0]
    df = pd.read_csv(f)
    df["date"] = df["date"].astype(str)
    df = df.sort_values("date").reset_index(drop=True)
    df["ret"] = df["close"].pct_change() * 100
    df["ret5"] = df["close"].pct_change(5) * 100
    df["ma20"] = df["close"].rolling(20).mean()
    return df


def atr(df: pd.DataFrame, n: int = 14) -> float:
    h, l, c = df["high"], df["low"], df["close"].shift(1)
    tr = pd.concat([h - l, (h - c).abs(), (l - c).abs()], axis=1).max(axis=1)
    return float(tr.rolling(n).mean().iloc[-1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--sector", default="sh000993")
    ap.add_argument("--news", action="store_true", help="嵌入 09:25 前资讯（联网）")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    code, sector = a.code, a.sector
    out = Path(a.out or f"/tmp/{code}_briefs")
    out.mkdir(parents=True, exist_ok=True)
    dl, ix = daily(code), idx_daily("sh000001")
    sc = idx_daily(sector)
    m5 = pd.read_csv(ROOT / M5.format(code=code))
    m5["date"] = m5["date"].astype(str)
    m5["hm"] = m5["hm"].astype(str)

    news: list[dict] = []
    if a.news:
        try:
            res = stock_news.build(code, pages=4, days=120, only=["news"])
            news = res.get("news", [])
        except Exception as e:  # 网络失败不阻塞
            print(f"[warn] 新闻获取失败 {type(e).__name__}")

    dates = sorted(m5["date"].unique())
    lines = [f"# {code} 逐日信息包索引", "", f"共 {len(dates)} 个交易日：{dates[0]} ~ {dates[-1]}", ""]
    for d in dates:
        i = dl.index[dl["date"] < d]
        if len(i) < 2:
            continue
        k = int(i[-1])
        pv = dl.iloc[k]
        hist = dl.iloc[: k + 1]
        s = sc[sc["date"] < d].iloc[-1]
        u = ix[ix["date"] < d].iloc[-1]
        px = m5[m5["date"] == d].reset_index(drop=True)
        if px.empty or "09:35" not in set(px["hm"]):
            continue
        o = float(px["open"].iloc[0])
        pc = float(pv["close"])
        gap = (o / pc - 1) * 100
        sup = max(float(pv["low"]), round(2 * pc - float(pv["high"]), 2))
        res = min(float(pv["high"]), round(2 * pc - float(pv["low"]), 2))
        at = atr(hist)
        b935 = px[px["hm"] == "09:35"]
        seg935 = px[px["hm"] <= "09:35"]
        seg1000 = px[(px["hm"] > "09:35") & (px["hm"] <= "10:00")]
        c1000 = float(px[px["hm"] <= "10:00"]["close"].iloc[-1])

        news_lines = []
        for nw in news:
            dd = str(nw.get("date", ""))[:10]
            hm = str(nw.get("time", ""))[:5]
            if not dd:
                continue
            # 严格截断：当日只在 09:25 前用；更早的日期可用；未来一律剔除
            if dd == d and hm and hm <= "09:25":
                news_lines.append(f"- {dd} {hm} {nw.get('title','')}")
            elif dd < d and dd >= (pd.Timestamp(d) - pd.Timedelta(days=5)).strftime("%Y-%m-%d"):
                news_lines.append(f"- {dd} {hm} {nw.get('title','')}")
        news_lines = sorted(set(news_lines), reverse=True)[:8]

        md = [f"# {code} {d}", "",
              "## 【盘前 09:15 可见】", "",
              f"- 昨收 {pc:.2f}｜昨日 开 {float(pv['open']):.2f} 高 {float(pv['high']):.2f} "
              f"低 {float(pv['low']):.2f} 收 {pc:.2f}"
              f"｜昨日涨跌 {(pc/float(dl.iloc[k-1]['close'])-1)*100:+.2f}%｜昨日量 {float(pv['volume']):.0f}",
              f"- ATR14 {at:.2f}（{at/pc*100:.2f}%）",
              f"- 支撑 {sup:.2f}｜阻力 {res:.2f}｜区间宽度 {(res-sup)/at:.2f}ATR",
              f"- 上证 昨收 {float(u['close']):.2f}（前一日 {u['ret']:+.2f}%，距20日线 "
              f"{(float(u['close'])/float(u['ma20'])-1)*100:+.2f}%）",
              f"- 板块 昨收 {float(s['close']):.2f}（前一日 {s['ret']:+.2f}%，5日 {s['ret5']:+.2f}%）",
              f"- 开盘 {o:.2f}｜缺口 {gap:+.2f}%", ""]
        if a.news:
            md += ["## 【09:25 前资讯】", ""] + (news_lines or ["- （无）"]) + [""]
        md += ["## 【09:35 时点】", "",
               f"- 09:35 收盘 {float(seg935['close'].iloc[-1]):.2f}｜最低 {float(seg935['low'].min()):.2f}"
               f"｜最高 {float(seg935['high'].max()):.2f}",
               f"- 相对开盘 {(float(seg935['close'].iloc[-1])/o-1)*100:+.2f}%", ""]
        rows = "\n".join(f"  {r.hm}  O{r.open:.2f} H{r.high:.2f} L{r.low:.2f} C{r.close:.2f} V{r.volume:.0f}"
                         for r in seg1000.itertuples())
        md += ["## 【10:00 时点新增】", "", rows or "  （无）", "",
               f"- 10:00 现价 {c1000:.2f}｜相对开盘 {(c1000/o-1)*100:+.2f}%｜相对昨收 {(c1000/pc-1)*100:+.2f}%", ""]
        (out / f"{d}.md").write_text("\n".join(md), encoding="utf-8")
        lines.append(f"- [{d}]({d}.md) 缺口 {gap:+.2f}% 09:35 {(float(seg935['close'].iloc[-1])/o-1)*100:+.2f}% "
                     f"10:00 {(c1000/o-1)*100:+.2f}%")
    (out / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已生成 {len(dates)} 份 → {out}")
    print("\n".join(lines[3:9]))


if __name__ == "__main__":
    main()
