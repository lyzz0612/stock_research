# -*- coding: utf-8 -*-
"""补 13 只重点股日线缓存到 2026-12-30（腾讯 newfqkline，前复权）。

用法（不依赖 cwd）：python3 experiments/2026-12-31_premarket/scripts/fetch_daily.py
缓存命名与 scripts/fetch.py 一致，scripts/t0_orders.py 可直接命中。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "scripts").is_dir() and (p / "experiments").is_dir())
sys.path.insert(0, str(ROOT / "scripts"))

import _common as common  # noqa: E402
import t0_fetch  # noqa: E402

DATES = ("2025-09-01", "2026-12-30")
CODES = ["603799", "601168", "000960", "000969", "002156", "002241", "002517",
         "002532", "002558", "600563", "600711", "600988", "601233"]


def main() -> None:
    common.init_console()
    start, end = DATES
    frames = []
    for code in CODES:
        sym = common.normalize_symbol(code)
        rows, err = t0_fetch._fetch_kline_symbol(sym, start, end)
        if err:
            print(f"{sym} 失败: {err}", file=sys.stderr)
            continue
        df = pd.DataFrame(rows, columns=t0_fetch.DAILY_COLUMNS)
        path = common.cache_file("a", sym, "daily", "qfq", start, end)
        common.save_cache(df, path, {
            "source": "tencent.proxy.finance.qq.com ifzqgtimg newfqkline (qfq)",
            "market": "a", "symbol": sym, "freq": "daily", "adjust": "qfq",
            "start": start, "end": end,
        })
        last = df.iloc[-1]
        print(f"{sym} {len(df)} 根，最后 {last['date']} 收 {last['close']} "
              f"高 {last['high']} 低 {last['low']}")
        frames.append(df)

    all_df = pd.concat(frames, ignore_index=True)
    out = common.DATA_DIR / f"a_pool13_daily_qfq_{start}_{end}.csv"
    common.save_cache(all_df, out, {
        "source": "tencent.proxy.finance.qq.com ifzqgtimg newfqkline (qfq)",
        "market": "a", "symbol": "pool13", "freq": "daily", "adjust": "qfq",
        "start": start, "end": end, "note": "13 只 T0 重点关注股合并快照",
    })
    print(f"合并 {len(all_df)} 行 -> {out.name}")


if __name__ == "__main__":
    main()
