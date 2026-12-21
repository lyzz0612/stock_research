# -*- coding: utf-8 -*-
"""T0 选股全市场数据快照抓取：股票池 + 日线 + 基本面，写入 data/ 缓存。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\t0_fetch.py --date 2026-12-18
  .venv\\Scripts\\python.exe scripts\\t0_fetch.py --date 2026-12-18 --lookback-days 200 --workers 12
  .venv\\Scripts\\python.exe scripts\\t0_fetch.py --date 2026-12-18 --refresh

数据来源（本机实测可用）:
  - 股票池 / 简称 / 交易状态: baostock query_all_stock
  - 日线（前复权 OHLCV、换手率、成交额）: 腾讯
    proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get
  - 业绩报表（营收、净利、ROE、毛利率、每股指标、行业）: akshare stock_yjbb_em
  - 资产负债表（资产负债率）: akshare stock_zcfz_em

缓存文件（命名沿用 data/ 约定，symbol 固定为 all）:
  - data/a_all_universe_none_{as_of}_{as_of}.csv
  - data/a_all_daily_qfq_{start}_{as_of}.csv
  - data/a_all_fundamental_none_{report_date}_{as_of}.csv
每个 CSV 旁有同名 .meta.json 记录来源、区间、抓取时间等。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import re
import sys
import time

import pandas as pd
import requests

import _common as common

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}
TENCENT_KLINE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"

# 日线需要的列（顺序固定）
DAILY_COLUMNS = ["symbol", "code", "date", "open", "high", "low", "close",
                 "volume", "turnover", "amount"]


# ---------------------------------------------------------------------------
# 缓存路径
# ---------------------------------------------------------------------------
def universe_cache_path(as_of: str):
    return common.DATA_DIR / f"a_all_universe_none_{as_of}_{as_of}.csv"


def daily_range(as_of: str, lookback_days: int) -> tuple[str, str]:
    end = dt.date.fromisoformat(as_of)
    start = end - dt.timedelta(days=lookback_days)
    return start.isoformat(), end.isoformat()


def daily_cache_path(as_of: str, lookback_days: int = 200):
    start, end = daily_range(as_of, lookback_days)
    return common.DATA_DIR / f"a_all_daily_qfq_{start}_{end}.csv"


def latest_report_date(as_of: str) -> str:
    """as_of 之前披露最完整的最新报告期（保守，避免用未披露完的报告）。"""
    d = dt.date.fromisoformat(as_of)
    y, m = d.year, d.month
    if m >= 11:          # 三季报（10-31 截止）全部披露完
        return f"{y}-09-30"
    if m >= 9:           # 半年报（8-31 截止）全部披露完
        return f"{y}-06-30"
    if m >= 5:           # 一季报（4-30 截止）全部披露完
        return f"{y}-03-31"
    return f"{y - 1}-09-30"


def fundamental_cache_path(as_of: str):
    report = latest_report_date(as_of)
    return common.DATA_DIR / f"a_all_fundamental_none_{report}_{as_of}.csv"


def _read_csv(path, **kwargs) -> pd.DataFrame:
    return pd.read_csv(path, dtype={"code": str, "symbol": str}, **kwargs)


# ---------------------------------------------------------------------------
# 股票池（baostock）
# ---------------------------------------------------------------------------
def _is_a_share(code: str) -> bool:
    """baostock 代码如 sh.600000 -> A 股股票（剔除指数/基金/B 股）。"""
    m = re.match(r"^(sh|sz|bj)\.(\d{6})$", str(code))
    if not m:
        return False
    mk, n = m.group(1), m.group(2)
    if mk == "sh":
        return n.startswith(("60", "68"))
    if mk == "sz":
        return n.startswith(("00", "30"))
    if mk == "bj":
        return n.startswith(("4", "8", "92"))
    return False


def ensure_universe(as_of: str, refresh: bool = False) -> pd.DataFrame:
    path = universe_cache_path(as_of)
    if path.exists() and not refresh:
        return _read_csv(path)

    import baostock as bs

    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"baostock 登录失败: {lg.error_msg}")
    try:
        rs = bs.query_all_stock(day=as_of)
        rows = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
        if rs.error_code != "0":
            raise RuntimeError(f"baostock query_all_stock 失败: {rs.error_msg}")
    finally:
        bs.logout()

    raw = pd.DataFrame(rows, columns=rs.fields)
    raw = raw[raw["code"].map(_is_a_share)].copy()
    df = pd.DataFrame({
        "code": raw["code"].str[-6:],
        "symbol": raw["code"].str.replace(".", "", regex=False),
        "name": raw["code_name"].astype(str),
        "trade_status": pd.to_numeric(raw["tradeStatus"], errors="coerce").fillna(0).astype(int),
    }).reset_index(drop=True)
    common.save_cache(df, path, {
        "source": "baostock.query_all_stock",
        "market": "a", "symbol": "all", "freq": "universe", "adjust": "none",
        "start": as_of, "end": as_of, "as_of": as_of,
    })
    return df


# ---------------------------------------------------------------------------
# 日线（腾讯）
# ---------------------------------------------------------------------------
def _parse_kline(symbol: str, start: str, end: str, payload: dict) -> list[tuple]:
    d = payload["data"][symbol]
    rows = d.get("qfqday") or d.get("day") or []
    # 腾讯成交量：科创板（688/689）为股，其余主板/创业板/北交所为手
    factor = 1.0 if symbol.startswith(("sh688", "sh689")) else 100.0
    out = []
    for row in rows:
        if len(row) < 6:
            continue
        date = str(row[0])[:10]
        if date < start or date > end:
            continue
        try:
            open_, close, high, low = (float(row[1]), float(row[2]),
                                       float(row[3]), float(row[4]))
            volume = float(row[5]) * factor
        except (TypeError, ValueError):
            continue
        turnover = float(row[7]) if len(row) > 7 and row[7] not in ("", None) else float("nan")
        amount = float(row[8]) * 10000 if len(row) > 8 and row[8] not in ("", None) else float("nan")
        out.append((symbol, symbol[2:], date, open_, high, low, close,
                    volume, turnover, amount))
    return out


def _fetch_kline_symbol(symbol: str, start: str, end: str, attempts: int = 3):
    """抓单只股票日线，返回 (rows, error)。"""
    year = end[:4]
    params = {
        "_var": f"kline_dayqfq{year}",
        "param": f"{symbol},day,{start},{end},640,qfq",
        "r": "0.8",
    }
    last_err = None
    for attempt in range(attempts):
        try:
            r = requests.get(TENCENT_KLINE_URL, params=params, headers=UA, timeout=15)
            r.raise_for_status()
            text = r.text
            idx = text.find("={")
            if idx < 0:
                raise ValueError("响应格式异常")
            payload = json.loads(text[idx + 1:])
            if payload.get("code") not in (0, "0"):
                raise ValueError(f"code={payload.get('code')} msg={payload.get('msg')}")
            return _parse_kline(symbol, start, end, payload), None
        except Exception as exc:  # noqa: BLE001 - 逐只重试，失败记录进 meta
            last_err = exc
            time.sleep(0.5 * (attempt + 1))
    return [], f"{type(last_err).__name__}: {last_err}"


def ensure_daily(as_of: str, lookback_days: int = 200, workers: int = 12,
                 refresh: bool = False) -> pd.DataFrame:
    path = daily_cache_path(as_of, lookback_days)
    if path.exists() and not refresh:
        return _read_csv(path)

    start, end = daily_range(as_of, lookback_days)
    universe = ensure_universe(as_of, refresh=False)
    symbols = universe["symbol"].tolist()
    print(f"[daily] {start} ~ {end} 全市场 {len(symbols)} 只，并发 {workers} 抓取中...", flush=True)

    rows: list[tuple] = []
    failures: list[dict] = []
    t0 = time.time()
    done = 0
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(_fetch_kline_symbol, s, start, end): s for s in symbols}
        for fut in cf.as_completed(futures):
            sym = futures[fut]
            try:
                got, err = fut.result()
            except Exception as exc:  # noqa: BLE001
                got, err = [], f"{type(exc).__name__}: {exc}"
            rows.extend(got)
            if err:
                failures.append({"symbol": sym, "error": err})
            done += 1
            if done % 500 == 0:
                print(f"[daily] {done}/{len(symbols)} 已处理，用时 {time.time() - t0:.1f}s", flush=True)

    df = pd.DataFrame(rows, columns=DAILY_COLUMNS)
    if not df.empty:
        df = df.sort_values(["code", "date"]).reset_index(drop=True)
    common.save_cache(df, path, {
        "source": "tencent.proxy.finance.qq.com ifzqgtimg newfqkline (qfq)",
        "market": "a", "symbol": "all", "freq": "daily", "adjust": "qfq",
        "start": start, "end": end, "as_of": as_of,
        "universe_count": len(symbols),
        "failed_count": len(failures),
        "failed_sample": failures[:50],
        "notes": ("volume 统一为股；turnover 为百分数(%)；amount 为元；"
                  "科创板(688/689) 成交量原始为股，其余为手已换算；价格为前复权"),
    })
    print(f"[daily] 完成：{len(df)} 行，{df['code'].nunique() if not df.empty else 0} 只，"
          f"失败 {len(failures)} 只，用时 {time.time() - t0:.1f}s -> {path.name}", flush=True)
    return df


# ---------------------------------------------------------------------------
# 基本面（东财业绩报表 + 资产负债表）
# ---------------------------------------------------------------------------
def _fetch_yjbb(report_date: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_yjbb_em(date=report_date.replace("-", ""))
    ren = {
        "股票代码": "code", "股票简称": "name", "每股收益": "eps",
        "营业总收入-营业总收入": "revenue",
        "营业总收入-同比增长": "revenue_yoy",
        "净利润-净利润": "net_profit",
        "净利润-同比增长": "net_profit_yoy",
        "每股净资产": "bps", "净资产收益率": "roe_report",
        "每股经营现金流量": "ocf_ps", "销售毛利率": "gross_margin",
        "所处行业": "industry", "最新公告日期": "announce_date",
    }
    df = raw.rename(columns=ren)
    keep = [c for c in ren.values() if c in df.columns]
    df = df[keep].copy()
    df["code"] = df["code"].astype(str).str.zfill(6).str[-6:]
    for col in ("eps", "revenue", "revenue_yoy", "net_profit", "net_profit_yoy",
                "bps", "roe_report", "ocf_ps", "gross_margin"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "announce_date" in df.columns:
        df["announce_date"] = df["announce_date"].astype(str).str[:10]
    return df.drop_duplicates(subset=["code"], keep="last").reset_index(drop=True)


def _fetch_zcfz(report_date: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_zcfz_em(date=report_date.replace("-", ""))
    ren = {
        "股票代码": "code", "资产负债率": "debt_ratio", "股东权益合计": "equity",
        "资产-总资产": "total_assets", "负债-总负债": "total_liab",
        "公告日期": "balance_announce_date",
    }
    df = raw.rename(columns=ren)
    keep = [c for c in ren.values() if c in df.columns]
    df = df[keep].copy()
    df["code"] = df["code"].astype(str).str.zfill(6).str[-6:]
    for col in ("debt_ratio", "equity", "total_assets", "total_liab"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "balance_announce_date" in df.columns:
        df["balance_announce_date"] = df["balance_announce_date"].astype(str).str[:10]
    return df.drop_duplicates(subset=["code"], keep="last").reset_index(drop=True)


def _ttm_periods(report_date: str) -> tuple[str, str]:
    """非年报报告期 -> (上年年报, 上年同期)。"""
    d = dt.date.fromisoformat(report_date)
    prev_year = d.year - 1
    return f"{prev_year}-12-31", f"{prev_year}-{d.month:02d}-{d.day:02d}"


def ensure_fundamentals(as_of: str, refresh: bool = False) -> pd.DataFrame:
    path = fundamental_cache_path(as_of)
    if path.exists() and not refresh:
        return _read_csv(path)

    report = latest_report_date(as_of)
    universe_codes = set(ensure_universe(as_of, refresh=False)["code"])

    def _clean(df: pd.DataFrame) -> pd.DataFrame:
        df = df[df["code"].isin(universe_codes)].copy()
        if "announce_date" in df.columns:
            df = df[df["announce_date"].astype(str) <= as_of]
        return df.reset_index(drop=True)

    print(f"[fundamental] 报告期 {report}，as_of {as_of}，抓取业绩报表...", flush=True)
    latest = _clean(_fetch_yjbb(report))

    # TTM：年报直接取年报；季报/半年报 = 上年年报 + 本期 - 上年同期
    if report.endswith("12-31"):
        ttm = latest[["code", "revenue", "net_profit"]].rename(
            columns={"revenue": "revenue_ttm", "net_profit": "net_profit_ttm"})
        ttm_basis = "latest annual report"
    else:
        annual_date, prev_date = _ttm_periods(report)
        annual = _clean(_fetch_yjbb(annual_date))
        prev = _clean(_fetch_yjbb(prev_date))
        ttm = (latest[["code", "revenue", "net_profit"]]
               .merge(annual[["code", "revenue", "net_profit"]],
                      on="code", how="left", suffixes=("", "_annual"))
               .merge(prev[["code", "revenue", "net_profit"]],
                      on="code", how="left", suffixes=("", "_prev")))
        ttm["revenue_ttm"] = ttm["revenue"] + ttm["revenue_annual"] - ttm["revenue_prev"]
        ttm["net_profit_ttm"] = (ttm["net_profit"] + ttm["net_profit_annual"]
                                 - ttm["net_profit_prev"])
        ttm = ttm[["code", "revenue_ttm", "net_profit_ttm"]]
        ttm_basis = f"{annual_date} annual + {report} - {prev_date}"

    print("[fundamental] 抓取资产负债表（资产负债率）...", flush=True)
    balance = _clean(_fetch_zcfz(report))
    balance = balance[[c for c in ("code", "debt_ratio", "equity", "total_assets",
                                   "total_liab", "balance_announce_date")
                       if c in balance.columns]]

    df = (latest.merge(ttm, on="code", how="left")
                .merge(balance, on="code", how="left"))
    df["report_date"] = report
    df = df.drop(columns=["name"])
    common.save_cache(df, path, {
        "source": "akshare.stock_yjbb_em + akshare.stock_zcfz_em (东财 datacenter)",
        "market": "a", "symbol": "all", "freq": "fundamental", "adjust": "none",
        "start": report, "end": as_of, "as_of": as_of,
        "report_date": report, "ttm_basis": ttm_basis,
        "notes": ("各字段为报告期累计值（如 revenue/net_profit）；TTM 为滚动四季度值；"
                  "announce_date <= as_of 过滤，避免未来信息；ROE 等为报告期值，"
                  "PE/PB/市值/ROE_TTM 由 screen_t0.py 用 as_of 收盘价计算"),
    })
    print(f"[fundamental] 完成：{len(df)} 只 -> {path.name}", flush=True)
    return df


def ensure_all(as_of: str, lookback_days: int = 200, workers: int = 12,
               refresh: bool = False) -> None:
    ensure_universe(as_of, refresh=refresh)
    ensure_daily(as_of, lookback_days=lookback_days, workers=workers, refresh=refresh)
    ensure_fundamentals(as_of, refresh=refresh)


def main(argv=None) -> None:
    common.init_console()
    parser = argparse.ArgumentParser(description="T0 选股全市场数据快照抓取（缓存到 data/）")
    parser.add_argument("--date", required=True, help="数据截止交易日 YYYY-MM-DD，如上周五 2026-12-18")
    parser.add_argument("--lookback-days", type=int, default=200,
                        help="日线回溯的自然日天数（默认 200，约 135 个交易日）")
    parser.add_argument("--workers", type=int, default=12, help="日线并发抓取数（默认 12）")
    parser.add_argument("--refresh", action="store_true", help="忽略已有缓存强制重拉")
    args = parser.parse_args(argv)
    as_of = common.norm_date(args.date)
    try:
        ensure_all(as_of, lookback_days=args.lookback_days,
                   workers=args.workers, refresh=args.refresh)
    except Exception as exc:  # noqa: BLE001
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
