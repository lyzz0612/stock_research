# -*- coding: utf-8 -*-
"""中长线策略第一步：构建股票池。

数据源：
  - 东财 datacenter RPT_LICO_FN_CPD：全市场业绩报表（营收/净利润/EPS/板块）
  - 腾讯快照 qt.gtimg.cn：当前价/市值/PE/PB/成交额（批量 50 只一次）

筛选：只保留主板（上交所主板 / 深交所主板），剔除科创板、创业板、风险警示板；
      净利润 > 0；按总市值降序取前 N 只。

用法（仓库根目录）:
  .venv/bin/python experiments/2026-12-22_midlong-momentum/scripts/build_pool.py
  .venv/bin/python ... --top 150 --out experiments/2026-12-22_midlong-momentum/pool.csv
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
OUT_DEFAULT = ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"

EM = "https://datacenter-web.eastmoney.com/api/data/v1/get"
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
KEEP_MARKETS = {"上交所主板", "深交所主板"}


def fetch_financials(report_date: str = "2025-12-31") -> pd.DataFrame:
    """拉全市场业绩报表（分页）。"""
    cols = ("SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_MARKET,REPORTDATE,"
            "TOTAL_OPERATE_INCOME,PARENT_NETPROFIT,BASIC_EPS")
    rows, page = [], 1
    while True:
        q = {"reportName": "RPT_LICO_FN_CPD", "columns": cols,
             "filter": f"(REPORTDATE='{report_date}')",
             "pageSize": "500", "pageNumber": str(page),
             "sortColumns": "PARENT_NETPROFIT", "sortTypes": "-1"}
        j = requests.get(EM, params=q, headers=UA, timeout=25).json()
        res = j.get("result") or {}
        data = res.get("data") or []
        if not data:
            break
        rows.extend(data)
        pages = int(res.get("pages") or 1)
        if page >= pages:
            break
        page += 1
        time.sleep(0.35)
    df = pd.DataFrame(rows)
    df["code"] = df["SECURITY_CODE"].astype(str).str.zfill(6)
    df["name"] = df["SECURITY_NAME_ABBR"]
    df["market"] = df["TRADE_MARKET"]
    df["revenue"] = pd.to_numeric(df["TOTAL_OPERATE_INCOME"], errors="coerce")
    df["net_profit"] = pd.to_numeric(df["PARENT_NETPROFIT"], errors="coerce")
    df["eps"] = pd.to_numeric(df["BASIC_EPS"], errors="coerce")
    return df


def fetch_quotes(codes: list[str], batch: int = 50, pause: float = 0.5) -> pd.DataFrame:
    """腾讯快照批量取当前行情与估值。"""
    out = []
    for i in range(0, len(codes), batch):
        chunk = codes[i:i + batch]
        q = ",".join(("sh" if c.startswith("6") else "sz") + c for c in chunk)
        try:
            r = requests.get(f"https://qt.gtimg.cn/q={q}",
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            r.encoding = "gbk"
            for line in r.text.strip().split(";"):
                if "=" not in line:
                    continue
                v = line.split("=")[1].strip('"').split("~")
                if len(v) < 47:
                    continue
                def f(idx, default=0.0):
                    try:
                        return float(v[idx])
                    except Exception:
                        return default
                out.append({"code": v[2], "price": f(3), "prev_close": f(4),
                            "amount_wan": f(37), "pe_ttm": f(39),
                            "float_cap": f(44), "total_cap": f(45), "pb": f(46)})
        except Exception as exc:
            print(f"[warn] 快照批次 {i//batch} 失败: {type(exc).__name__}")
        time.sleep(pause)
    return pd.DataFrame(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report-date", default="2025-12-31")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--min-amount-wan", type=float, default=8000,
                    help="最低日成交额（万元），过滤流动性不足的票")
    ap.add_argument("--min-cap", type=float, default=50, help="最小总市值（亿）")
    ap.add_argument("--random-sample", type=int, default=0,
                    help="随机抽样只数（0=按市值取前 top）。抽样可降低「只挑当前大市值」的幸存者偏差")
    ap.add_argument("--max-cap", type=float, default=800, help="最大总市值（亿），默认剔除超大盘")
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    a = ap.parse_args()

    fin = fetch_financials(a.report_date)
    print(f"业绩报表 {a.report_date}: {len(fin)} 条，覆盖 {fin['code'].nunique()} 只")
    main_board = fin[fin["market"].isin(KEEP_MARKETS)].copy()
    main_board = main_board[main_board["net_profit"] > 0]
    main_board = main_board.drop_duplicates("code")
    print(f"主板 + 净利润>0: {len(main_board)} 只")

    q = fetch_quotes(sorted(main_board["code"].tolist()))
    print(f"行情: {len(q)} 只")
    df = main_board.merge(q, on="code", how="inner")
    df = df[(df["total_cap"] >= a.min_cap) & (df["total_cap"] <= a.max_cap)
            & (df["amount_wan"] >= a.min_amount_wan)]
    print(f"市值 {a.min_cap:.0f}~{a.max_cap:.0f} 亿 + 流动性过滤后: {len(df)} 只")
    if a.random_sample and a.random_sample < len(df):
        df = df.sample(n=a.random_sample, random_state=42)
        print(f"随机抽样 {a.random_sample} 只（seed=42，降低幸存者偏差）")
    df = df.sort_values("total_cap", ascending=False).head(a.top)
    cols = ["code", "name", "market", "price", "total_cap", "float_cap", "pe_ttm",
            "pb", "amount_wan", "revenue", "net_profit", "eps"]
    df = df[cols].reset_index(drop=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(a.out, index=False, encoding="utf-8-sig")
    print(f"\n池子已保存: {a.out}")
    print(df.head(10).to_string(index=False))
    print(f"\n统计：市值中位 {df['total_cap'].median():.0f} 亿｜PE 中位 {df['pe_ttm'].median():.1f}"
          f"｜PB 中位 {df['pb'].median():.2f}｜成交额中位 {df['amount_wan'].median():.0f} 万")


if __name__ == "__main__":
    main()
