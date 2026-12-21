# -*- coding: utf-8 -*-
"""常见股票信息获取脚本（仅使用项目 .venv）。

用法:
  .venv\\Scripts\\python.exe scripts\\fetch.py <子命令> [参数]

子命令:
  quote      实时行情 + 五档（腾讯）
  mkline     当日分钟 K 线（腾讯 mkline）
  minute     多日分钟 K 线（akshare/腾讯，约最近 1970 根）
  daily      A 股历史日线（akshare/腾讯，自动缓存到 data/）
  index      指数日线（akshare/腾讯，自动缓存到 data/）
  ticks      当日逐笔成交（akshare/腾讯）
  calendar   交易日历
  financial  财务摘要 / 财务指标
  lhb        龙虎榜明细
  ztpool     涨停股池
  news       个股新闻
  notice     全市场公告
  yf         美股/港股等（yfinance）

通用输出参数（写在子命令之后）:
  --json   输出 JSON
  --all    文本模式显示全部行（默认仅最后 10 行）
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys

import pandas as pd
import requests

import _common as common

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}


def cmd_quote(args) -> None:
    syms = [common.normalize_symbol(c) for c in args.codes]
    r = requests.get("https://qt.gtimg.cn/q=" + ",".join(syms), headers=UA, timeout=10)
    r.raise_for_status()
    text = r.content.decode("gbk", errors="replace")
    quotes = []
    for line in text.strip().splitlines():
        m = re.search(r'v_([a-z0-9]+)="([^"]*)"', line)
        if not m:
            continue
        f = m.group(2).split("~")
        if len(f) < 35:
            print(f"跳过无行情数据: {m.group(1)}", file=sys.stderr)
            continue

        def num(i):
            try:
                return float(f[i])
            except (ValueError, IndexError):
                return None

        quotes.append({
            "name": f[1], "code": f[2], "price": num(3), "prev_close": num(4), "open": num(5),
            "high": num(33), "low": num(34), "volume_lots": num(6), "time": f[30],
            "bids": [{"price": num(9 + 2 * i), "volume_lots": num(10 + 2 * i)} for i in range(5)],
            "asks": [{"price": num(19 + 2 * i), "volume_lots": num(20 + 2 * i)} for i in range(5)],
        })
    if args.json:
        print(json.dumps(quotes, ensure_ascii=False, indent=2))
        return
    if not quotes:
        print("(无数据)")
        return
    for q in quotes:
        print(f"[{q['name']} {q['code']}] 最新 {q['price']}  昨收 {q['prev_close']}  今开 {q['open']}"
              f"  最高 {q['high']}  最低 {q['low']}  量(手) {q['volume_lots']}  时间 {q['time']}")
        print("  买盘: " + "  ".join(
            f"{x['price']}×{x['volume_lots']}" for x in q["bids"] if x["price"]))
        print("  卖盘: " + "  ".join(
            f"{x['price']}×{x['volume_lots']}" for x in q["asks"] if x["price"]))


def cmd_mkline(args) -> None:
    sym = common.normalize_symbol(args.code)
    r = requests.get("https://ifzq.gtimg.cn/appstock/app/kline/mkline",
                     params={"param": f"{sym},{args.period},,{args.count}"}, headers=UA, timeout=10)
    r.raise_for_status()
    data = r.json()["data"][sym]
    name = data["qt"][sym][1]
    rows = data.get(args.period) or []
    records = [
        {"time": b[0], "open": float(b[1]), "high": float(b[3]), "low": float(b[4]),
         "close": float(b[2]), "volume": float(b[5])}
        for b in rows
    ]
    df = pd.DataFrame(records, columns=["time", "open", "high", "low", "close", "volume"])
    common.emit_dataframe(df, args.json, args.all, header=f"[{name} {sym}] {args.period} K线")


def cmd_minute(args) -> None:
    import akshare as ak
    sym = common.normalize_symbol(args.code)
    adjust = "" if args.adjust == "none" else args.adjust
    df = ak.stock_zh_a_minute(symbol=sym, period=str(args.period), adjust=adjust)
    common.emit_dataframe(df, args.json, args.all,
                          header=f"{sym} {args.period} 分钟线（约最近 1970 根，akshare/腾讯）")


def cmd_daily(args) -> None:
    import akshare as ak
    sym = common.normalize_symbol(args.code)
    end = common.norm_date(args.end) if args.end else common.today()
    start = (common.norm_date(args.start) if args.start
             else (dt.date.fromisoformat(end) - dt.timedelta(days=365)).isoformat())
    api_adjust = "" if args.adjust == "none" else args.adjust

    def fetch():
        return ak.stock_zh_a_hist_tx(symbol=sym, start_date=start.replace("-", ""),
                                     end_date=end.replace("-", ""), adjust=api_adjust)

    df, origin = common.load_cached_or_fetch(
        "a", sym, "daily", args.adjust, start, end, fetch,
        "akshare.stock_zh_a_hist_tx", refresh=args.refresh)
    common.emit_dataframe(df, args.json, args.all,
                          header=f"{sym} 日线 {start} ~ {end} 复权={args.adjust}",
                          note=f"来源: {origin}")


def cmd_index(args) -> None:
    import akshare as ak
    sym = args.code.strip().lower()
    if not sym.startswith(("sh", "sz", "bj")):
        raise ValueError("指数代码需带市场前缀，如 sh000001、sz399001")
    end = common.norm_date(args.end) if args.end else common.today()
    start = (common.norm_date(args.start) if args.start
             else (dt.date.fromisoformat(end) - dt.timedelta(days=365)).isoformat())

    def fetch():
        return ak.stock_zh_index_daily_tx(symbol=sym, start_date=start.replace("-", ""),
                                          end_date=end.replace("-", ""))

    df, origin = common.load_cached_or_fetch(
        "a", sym, "index_daily", "none", start, end, fetch,
        "akshare.stock_zh_index_daily_tx", refresh=args.refresh)
    common.emit_dataframe(df, args.json, args.all,
                          header=f"{sym} 指数日线 {start} ~ {end}",
                          note=f"来源: {origin}")


def cmd_ticks(args) -> None:
    import akshare as ak
    sym = common.normalize_symbol(args.code)
    df = ak.stock_zh_a_tick_tx_js(symbol=sym)
    common.emit_dataframe(df, args.json, args.all, header=f"{sym} 当日逐笔成交（akshare/腾讯）")


def cmd_calendar(args) -> None:
    import akshare as ak
    df = ak.tool_trade_date_hist_sina()
    df["trade_date"] = df["trade_date"].astype(str)
    if args.start:
        df = df[df["trade_date"] >= common.norm_date(args.start)]
    if args.end:
        df = df[df["trade_date"] <= common.norm_date(args.end)]
    df = df.reset_index(drop=True)
    common.emit_dataframe(df, args.json, args.all, header="A股交易日历（akshare/新浪）")


def cmd_financial(args) -> None:
    import akshare as ak
    code = common.normalize_symbol(args.code)[-6:]
    if args.kind == "abstract":
        df = ak.stock_financial_abstract(symbol=code)
        header = f"{code} 财务摘要（akshare）"
        if not args.json and df.shape[1] > 10:
            df = df.iloc[:, :10]
            header += " — 文本仅显示最近 8 期，--json 输出全部列"
    else:
        year = args.start_year or str(dt.date.today().year - 1)
        df = ak.stock_financial_analysis_indicator(symbol=code, start_year=year)
        header = f"{code} 财务指标 起始年份={year}（akshare）"
    common.emit_dataframe(df, args.json, args.all, header=header)


def cmd_lhb(args) -> None:
    import akshare as ak
    end = common.norm_date(args.end) if args.end else common.today()
    start = (common.norm_date(args.start) if args.start
             else (dt.date.fromisoformat(end) - dt.timedelta(days=7)).isoformat())
    df = ak.stock_lhb_detail_em(start_date=start.replace("-", ""), end_date=end.replace("-", ""))
    common.emit_dataframe(df, args.json, args.all, header=f"龙虎榜 {start} ~ {end}（akshare/东财）")


def cmd_ztpool(args) -> None:
    import akshare as ak
    date = common.norm_date(args.date) if args.date else common.today()
    df = ak.stock_zt_pool_em(date=date.replace("-", ""))
    common.emit_dataframe(df, args.json, args.all, header=f"涨停股池 {date}（akshare/东财）")


def cmd_news(args) -> None:
    import akshare as ak
    code = common.normalize_symbol(args.code)[-6:]
    df = ak.stock_news_em(symbol=code)
    common.emit_dataframe(df, args.json, args.all, header=f"{code} 个股新闻（akshare/东财）")


def cmd_notice(args) -> None:
    import akshare as ak
    date = common.norm_date(args.date) if args.date else common.today()
    df = ak.stock_notice_report(symbol=args.type, date=date.replace("-", ""))
    if args.code:
        code = common.normalize_symbol(args.code)[-6:]
        df = df[df["代码"].astype(str).str[-6:] == code].reset_index(drop=True)
        header = f"{date} {code} 公告（类型={args.type}，akshare/东财）"
    else:
        header = f"{date} 全市场公告（类型={args.type}，akshare/东财）"
    common.emit_dataframe(df, args.json, args.all, header=header)


def cmd_yf(args) -> None:
    import yfinance as yf
    kwargs = {"interval": args.interval, "auto_adjust": args.auto_adjust}
    if args.start:
        kwargs["start"] = common.norm_date(args.start)
    if args.end:
        kwargs["end"] = common.norm_date(args.end)
    if not (args.start or args.end):
        kwargs["period"] = args.period
    df = yf.Ticker(args.ticker).history(**kwargs).reset_index()
    if "Date" in df.columns:
        s = pd.to_datetime(df["Date"])
        if s.dt.tz is not None:
            s = s.dt.tz_localize(None)
        df["Date"] = s.dt.strftime("%Y-%m-%d %H:%M:%S" if args.interval.endswith(("m", "h")) else "%Y-%m-%d")
    common.emit_dataframe(df, args.json, args.all, header=f"{args.ticker} {args.interval}（yfinance）")


def _build_parser() -> argparse.ArgumentParser:
    out = argparse.ArgumentParser(add_help=False)
    out.add_argument("--json", action="store_true", help="输出 JSON")
    out.add_argument("--all", action="store_true", help="文本模式显示全部行（默认仅最后 10 行）")

    parser = argparse.ArgumentParser(
        description="常见股票信息获取脚本（使用项目 .venv）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("quote", parents=[out], help="实时行情 + 五档（腾讯）")
    p.add_argument("codes", nargs="+", help="代码，可多个，如 600519 000001 sh000001")
    p.set_defaults(func=cmd_quote)

    p = sub.add_parser("mkline", parents=[out], help="当日分钟 K 线（腾讯 mkline）")
    p.add_argument("code")
    p.add_argument("--period", choices=["m1", "m5", "m15", "m30", "m60"], default="m1")
    p.add_argument("--count", type=int, default=320)
    p.set_defaults(func=cmd_mkline)

    p = sub.add_parser("minute", parents=[out], help="多日分钟 K 线（akshare/腾讯）")
    p.add_argument("code")
    p.add_argument("--period", choices=["1", "5", "15", "30", "60"], default="1")
    p.add_argument("--adjust", choices=["none", "qfq", "hfq"], default="none")
    p.set_defaults(func=cmd_minute)

    p = sub.add_parser("daily", parents=[out], help="A 股历史日线（自动缓存）")
    p.add_argument("code")
    p.add_argument("--start", help="起始日 YYYY-MM-DD，默认 end 往前一年")
    p.add_argument("--end", help="结束日 YYYY-MM-DD，默认今天")
    p.add_argument("--adjust", choices=["qfq", "none", "hfq"], default="qfq")
    p.add_argument("--refresh", action="store_true", help="忽略缓存强制重拉")
    p.set_defaults(func=cmd_daily)

    p = sub.add_parser("index", parents=[out], help="指数日线（自动缓存，代码需带市场前缀）")
    p.add_argument("code", help="如 sh000001、sz399001")
    p.add_argument("--start", help="起始日 YYYY-MM-DD，默认 end 往前一年")
    p.add_argument("--end", help="结束日 YYYY-MM-DD，默认今天")
    p.add_argument("--refresh", action="store_true", help="忽略缓存强制重拉")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("ticks", parents=[out], help="当日逐笔成交（akshare/腾讯）")
    p.add_argument("code")
    p.set_defaults(func=cmd_ticks)

    p = sub.add_parser("calendar", parents=[out], help="A 股交易日历")
    p.add_argument("--start")
    p.add_argument("--end")
    p.set_defaults(func=cmd_calendar)

    p = sub.add_parser("financial", parents=[out], help="财务摘要 / 财务指标")
    p.add_argument("code")
    p.add_argument("--kind", choices=["abstract", "indicator"], default="abstract")
    p.add_argument("--start-year", help="仅 indicator 使用，默认去年")
    p.set_defaults(func=cmd_financial)

    p = sub.add_parser("lhb", parents=[out], help="龙虎榜明细")
    p.add_argument("--start")
    p.add_argument("--end")
    p.set_defaults(func=cmd_lhb)

    p = sub.add_parser("ztpool", parents=[out], help="涨停股池")
    p.add_argument("--date", help="交易日 YYYY-MM-DD，默认今天")
    p.set_defaults(func=cmd_ztpool)

    p = sub.add_parser("news", parents=[out], help="个股新闻")
    p.add_argument("code")
    p.set_defaults(func=cmd_news)

    p = sub.add_parser("notice", parents=[out], help="全市场公告")
    p.add_argument("--date", help="YYYY-MM-DD，默认今天")
    p.add_argument("--type", default="全部", help="公告类型，默认 全部")
    p.add_argument("--code", help="只保留指定股票代码")
    p.set_defaults(func=cmd_notice)

    p = sub.add_parser("yf", parents=[out], help="美股/港股等（yfinance）")
    p.add_argument("ticker", help="如 AAPL、0700.HK")
    p.add_argument("--period", default="5d", help="如 5d/1mo/3mo/1y/max")
    p.add_argument("--interval", default="1d", help="如 1d/1h/5m")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--auto-adjust", action="store_true", help="使用复权价格")
    p.set_defaults(func=cmd_yf)

    return parser


def main(argv=None) -> None:
    common.init_console()
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
