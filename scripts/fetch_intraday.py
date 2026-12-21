# -*- coding: utf-8 -*-
"""拉取 A 股多尺度分钟 K 线并落盘缓存（新浪源，免登录）。

新浪 getKLineData 单次上限 1023 根，按 scale 换算可回溯：
  scale=5  → 约 22 个交易日
  scale=15 → 约 64 个交易日
  scale=30 → 约 128 个交易日
  scale=60 → 约 256 个交易日（约一年）
（5 分钟线腾讯最多 640 根≈13 天，东财/巨潮/雪球/财联社在本环境不可达，yfinance 被限流。）

用法：
  .venv/bin/python scripts/fetch_intraday.py 601168 002156 --scales 15,30,60
  .venv/bin/python scripts/fetch_intraday.py 601168 --scales 5 --refresh
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36",
      "Referer": "https://finance.sina.com.cn"}
URL = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
       "?symbol={sym}&scale={scale}&ma=no&datalen=1023")


def symbol(code: str) -> str:
    code = str(code).zfill(6)
    return ("sh" if code[0] == "6" else "sz") + code


def fetch(code: str, scale: int, refresh: bool = False) -> Path:
    sym = symbol(code)
    cache = sorted(DATA.glob(f"a_{sym}_min{scale}_*.csv"))
    if cache and not refresh:
        return cache[-1]
    r = requests.get(URL.format(sym=sym, scale=scale), headers=UA, timeout=20)
    rows = r.json()
    if not rows:
        raise RuntimeError(f"{sym} scale={scale} 返回空")
    df = pd.DataFrame(rows)
    df["date"] = df["day"].str[:10]
    df["hm"] = df["day"].str[11:16]
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[["date", "hm", "open", "high", "low", "close", "volume"]]
    start, end = df["date"].iloc[0], df["date"].iloc[-1]
    path = DATA / f"a_{sym}_min{scale}_{start}_{end}.csv"
    df.to_csv(path, index=False, encoding="utf-8")
    (DATA / f"a_{sym}_min{scale}_{start}_{end}.meta.json").write_text(json.dumps({
        "source": "sina.CN_MarketDataService.getKLineData",
        "symbol": sym, "freq": f"{scale}min", "adjust": "none",
        "start": start, "end": end, "rows": int(len(df)),
        "trading_days": int(df["date"].nunique()),
        "note": "单次上限 1023 根，越粗的尺度覆盖越久", 
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="+")
    ap.add_argument("--scales", default="15,30,60")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    for code in a.codes:
        for sc in [int(x) for x in a.scales.split(",")]:
            p = fetch(code, sc, a.refresh)
            df = pd.read_csv(p)
            print(f"{code} {sc:2d}min → {p.name}  {len(df):5d}根 / {df['date'].nunique():3d}个交易日  "
                  f"{df['date'].iloc[0]} ~ {df['date'].iloc[-1]}")


if __name__ == "__main__":
    main()
