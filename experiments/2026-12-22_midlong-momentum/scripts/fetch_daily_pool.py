# -*- coding: utf-8 -*-
"""中长线策略第二步：批量拉取池内股票的长期日线（前复权）。

数据源：腾讯 fqkline（单次上限 640 根，约 2.5 年，故按段向前拼接）。
限流：腾讯 WAF 连续请求会返回 501，故每次请求间隔 1.3s，失败退避重试 2 次。

输出：data/a_{sym}_daily_qfq_{start}_{end}.csv（含 date/open/high/low/close/volume）
      已存在的文件默认跳过，可断点续传。

用法:
  .venv/bin/python experiments/2026-12-22_midlong-momentum/scripts/fetch_daily_pool.py
  .venv/bin/python ... --start 2023-01-01 --limit 50
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
POOL = ROOT / "experiments/2026-12-22_midlong-momentum/pool.csv"
DATA = ROOT / "data"
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}


def sym(code: str) -> str:
    return ("sh" if code.startswith("6") else "sz") + code


def fetch_segment(s: str, start: str, end: str, count: int = 640) -> list[list]:
    u = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
         f"?param={s},day,{start},{end},{count},qfq")
    for attempt in range(3):
        try:
            r = requests.get(u, headers=UA, timeout=20)
            if r.status_code != 200 or not r.text.startswith("{"):
                time.sleep(2.5 * (attempt + 1))   # WAF 501，退避
                continue
            j = r.json()
            d = (j.get("data") or {}).get(s) or {}
            k = d.get("qfqday") or d.get("day") or []
            return k
        except Exception:
            time.sleep(2.0 * (attempt + 1))
    return []


def fetch_daily(code: str, start: str, end: str) -> pd.DataFrame:
    """新浪日线：一次取最近 1023 根（约 4 年），再按区间截断。"""
    s = sym(code)
    u = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
         f"?symbol={s}&scale=240&ma=no&datalen=1023")
    for attempt in range(3):
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0",
                                         "Referer": "https://finance.sina.com.cn"}, timeout=20)
            t = r.text.strip()
            if not t.startswith("["):
                time.sleep(1.5 * (attempt + 1))
                continue
            raw = json.loads(t)
            df = pd.DataFrame(raw)
            if df.empty:
                return df
            df = df.rename(columns={"day": "date"})
            for c in ("open", "high", "low", "close", "volume"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            df = df[["date", "open", "high", "low", "close", "volume"]].dropna()
            df = df[(df["date"] >= start) & (df["date"] <= end)]
            return df.sort_values("date").reset_index(drop=True)
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return pd.DataFrame()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default="2026-12-21")
    ap.add_argument("--limit", type=int, default=0, help="只拉前 N 只（调试用）")
    ap.add_argument("--pause", type=float, default=0.35)
    a = ap.parse_args()

    pool = pd.read_csv(POOL, dtype={"code": str})
    pool["code"] = pool["code"].str.zfill(6)
    if a.limit:
        pool = pool.head(a.limit)

    DATA.mkdir(exist_ok=True)
    ok = skip = fail = 0
    t0 = time.time()
    for i, row in pool.iterrows():
        code = row["code"]
        s = sym(code)
        path = DATA / f"a_{s}_daily_none_{a.start}_{a.end}.csv"
        if path.exists():
            skip += 1
            continue
        df = fetch_daily(code, a.start, a.end)
        if df.empty or len(df) < 200:
            fail += 1
            print(f"[{i+1}/{len(pool)}] {code} {row['name']} 失败（{len(df)} 行）")
            time.sleep(a.pause)
            continue
        df.to_csv(path, index=False, encoding="utf-8")
        (DATA / f"a_{s}_daily_none_{a.start}_{a.end}.meta.json").write_text(
            json.dumps({"source": "sina getKLineData scale=240", "symbol": s, "freq": "daily",
                        "adjust": "none", "start": df["date"].iloc[0], "end": df["date"].iloc[-1],
                        "rows": len(df), "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        ok += 1
        if ok % 20 == 0:
            el = time.time() - t0
            print(f"  已拉 {ok} 只，失败 {fail}，跳过 {skip}，用时 {el/60:.1f} 分钟")
        time.sleep(a.pause)

    print(f"\n完成：成功 {ok}、跳过 {skip}、失败 {fail}，总用时 {(time.time()-t0)/60:.1f} 分钟")


if __name__ == "__main__":
    main()
