# -*- coding: utf-8 -*-
"""个股消息面聚合：资讯 / 公告 / 股吧讨论 / 商品期货（行业景气）。

定位：量化拿不到、但能改变 T0 决策的信息。脚本只负责**取原始文本**，
判断（利好/利空、是否影响当日做T）由 agent 阅读后给出——这是本工具与量化因子最大的区别。

数据渠道（2026-12-21 实测可用）：
  新浪个股资讯   vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllNewsStock/symbol/sh601168.phtml
  新浪公司公告   vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllBulletin/stockid/601168.phtml
  东财股吧列表   guba.eastmoney.com/list,<code>.html        （页面内嵌 article_list JSON）
  新浪期货日线   stock2.finance.sina.com.cn/futures/api/.../InnerFuturesNewService.getDailyKLine
不可用：雪球（验证码）、财联社/金十（接口 404 或非 JSON）、巨潮/上交所公告（参数需登录）、东财 push2*。

用法（仓库根目录）:
  .venv/bin/python scripts/stock_news.py 601168                 # 默认：资讯 2 页 + 公告 2 页 + 股吧 1 页
  .venv/bin/python scripts/stock_news.py 601168 --pages 5 --days 90
  .venv/bin/python scripts/stock_news.py 601168 --only news,notice
  .venv/bin/python scripts/stock_news.py 601168 --futures CU0,ZN0 --fut-days 400
  .venv/bin/python scripts/stock_news.py 601168 --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re

import pandas as pd
import requests

import _common as common

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
SINA_NEWS = "https://vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllNewsStock/symbol/{sym}.phtml"
SINA_NOTICE = "https://vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllBulletin/stockid/{code}.phtml"
GUBA = "https://guba.eastmoney.com/list,{code}.html"
FUT = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{s}=/"
       "InnerFuturesNewService.getDailyKLine?symbol={s}")

# 与个股相关的商品代码（新浪内盘期货连续合约）
FUTURES_MAP = {
    "CU0": "沪铜", "ZN0": "沪锌", "PB0": "沪铅", "AL0": "沪铝", "NI0": "沪镍",
    "AU0": "沪金", "AG0": "沪银", "RB0": "螺纹钢", "I0": "铁矿石",
}


def _sym(code: str) -> str:
    return common.normalize_symbol(str(code).zfill(6))


def _get(url: str, **kw) -> requests.Response:
    r = requests.get(url, headers=UA, timeout=15, **kw)
    r.raise_for_status()
    return r


def news(code: str, pages: int = 2) -> list[dict]:
    """新浪个股资讯。返回 [{date, time, title, url}]，按时间倒序、已去重。"""
    sym = _sym(code)
    out, seen = [], set()
    for p in range(1, pages + 1):
        url = SINA_NEWS.format(sym=sym) + ("" if p == 1 else f"?Page={p}")
        r = _get(url)
        r.encoding = "gbk"
        seg = r.text[r.text.find('class="datelist"'):]
        pat = (r"(\d{4}-\d{2}-\d{2})&nbsp;(\d{2}:\d{2})&nbsp;&nbsp;"
               r"<a[^>]*href='([^']+)'[^>]*>(.*?)</a>")
        rows = re.findall(pat, seg, re.S)
        if not rows:
            break
        for d, hm, href, title in rows:
            key = (d, title)
            if key in seen:
                continue
            seen.add(key)
            out.append({"date": d, "time": hm, "title": re.sub(r"<.*?>", "", title).strip(), "url": href})
    return sorted(out, key=lambda x: (x["date"], x["time"]), reverse=True)


def notice(code: str, pages: int = 2) -> list[dict]:
    """新浪公司公告。返回 [{date, title, url}]。"""
    c = str(code).zfill(6)
    out, seen = [], set()
    for p in range(1, pages + 1):
        url = SINA_NOTICE.format(code=c) + ("" if p == 1 else f"?Page={p}")
        r = _get(url)
        r.encoding = "gbk"
        seg = r.text[r.text.find('class="datelist"'):]
        pat = r"(\d{4}-\d{2}-\d{2})(?:&nbsp;\d{2}:\d{2})?&nbsp;+<a[^>]*href='([^']+)'[^>]*>(.*?)</a>"
        rows = re.findall(pat, seg, re.S)
        if not rows:
            break
        for d, href, title in rows:
            key = (d, title)
            if key in seen:
                continue
            seen.add(key)
            out.append({"date": d, "title": re.sub(r"<.*?>", "", title).strip(), "url": href})
    return sorted(out, key=lambda x: x["date"], reverse=True)


def guba(code: str, pages: int = 1) -> list[dict]:
    """东财股吧帖子标题（散户情绪）。返回 [{title, read, reply, time}]。"""
    c = str(code).zfill(6)
    out = []
    for p in range(1, pages + 1):
        url = GUBA.format(code=c) + ("" if p == 1 else f",f_{p}.html")
        r = _get(url)
        r.encoding = "utf-8"
        i = r.text.find("var article_list=")
        if i < 0:
            break
        try:
            data, _ = json.JSONDecoder().raw_decode(r.text[i + len("var article_list="):])
        except json.JSONDecodeError:
            break
        for a in data.get("re", []):
            out.append({"title": a.get("post_title", ""),
                        "read": a.get("post_click_count"),
                        "reply": a.get("post_comment_count"),
                        "time": a.get("post_publish_time")})
    return out


def futures(symbols: list[str], days: int = 400, refresh: bool = False) -> dict:
    """内盘期货连续合约日线（行业景气代理）。返回 {symbol: {name, df}}。"""
    out = {}
    end = common.today()
    start = (dt.date.fromisoformat(end) - dt.timedelta(days=days * 2)).isoformat()
    for s in symbols:
        def fetch(sym=s):
            r = _get(FUT.format(s=sym))
            txt = r.text[r.text.find("(") + 1: r.text.rfind(")")]
            df = pd.DataFrame(json.loads(txt))
            df = df.rename(columns={"d": "date", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
            for c in ("open", "high", "low", "close", "volume"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            return df[["date", "open", "high", "low", "close", "volume"]]
        try:
            df, origin = common.load_cached_or_fetch("fut", s, "daily", "none", start, end, fetch,
                                                     "新浪内盘期货", refresh=refresh)
            df = df.tail(days)
            out[s] = {"name": FUTURES_MAP.get(s, s), "df": df, "origin": origin}
        except Exception as exc:
            out[s] = {"name": FUTURES_MAP.get(s, s), "error": f"{type(exc).__name__}: {exc}"}
    return out


def futures_summary(fut: dict) -> list[dict]:
    rows = []
    for s, v in fut.items():
        if "error" in v or v["df"].empty:
            rows.append({"symbol": s, "name": v["name"], "error": v.get("error", "空")})
            continue
        d = v["df"].reset_index(drop=True)
        c = d["close"]
        rows.append({"symbol": s, "name": v["name"], "last_date": str(d["date"].iloc[-1]),
                     "close": round(float(c.iloc[-1]), 1),
                     "ret1_pct": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2) if len(c) > 1 else None,
                     "ret5_pct": round(float(c.iloc[-1] / c.iloc[-6] - 1) * 100, 2) if len(c) > 5 else None,
                     "ret21_pct": round(float(c.iloc[-1] / c.iloc[-22] - 1) * 100, 2) if len(c) > 21 else None,
                     "ret252_pct": round(float(c.iloc[-1] / c.iloc[-253] - 1) * 100, 2) if len(c) > 252 else None,
                     "pct_in_2y": round(float((c.tail(500) < c.iloc[-1]).mean() * 100), 1)})
    return rows


def build(code: str, pages: int = 2, days: int = 90, only: list[str] | None = None,
          fut_syms: list[str] | None = None, fut_days: int = 400) -> dict:
    only = only or ["news", "notice", "guba"]
    end = common.today()
    since = (dt.date.fromisoformat(end) - dt.timedelta(days=days)).isoformat()
    res = {"code": str(code).zfill(6), "end": end, "days": days, "since": since}
    if "news" in only:
        res["news"] = [x for x in news(code, pages) if x["date"] >= since]
    if "notice" in only:
        res["notice"] = [x for x in notice(code, pages) if x["date"] >= since]
    if "guba" in only:
        res["guba"] = guba(code, max(1, pages // 2))
    if fut_syms:
        fut = futures(fut_syms, fut_days)
        res["futures"] = futures_summary(fut)
    return res


def print_text(res: dict) -> None:
    print(f"消息面聚合  {res['code']}  {res['since']} ~ {res['end']}")
    if "notice" in res:
        print(f"\n[公司公告] {len(res['notice'])} 条")
        for x in res["notice"][:30]:
            print(f"  {x['date']}  {x['title']}")
    if "news" in res:
        print(f"\n[个股资讯] {len(res['news'])} 条（近 {res['days']} 天）")
        for x in res["news"][:40]:
            print(f"  {x['date']} {x['time']}  {x['title']}")
    if "guba" in res:
        print(f"\n[股吧讨论] {len(res['guba'])} 条（按阅读排序，看情绪与关注点）")
        for x in sorted(res["guba"], key=lambda r: -(r.get("read") or 0))[:20]:
            print(f"  读{x.get('read') or 0:<6}评{x.get('reply') or 0:<4} {x['title'][:60]}")
    if "futures" in res:
        print("\n[相关商品期货]")
        for r in res["futures"]:
            if "error" in r:
                print(f"  {r['symbol']} {r['name']} 取数失败 {r['error']}")
                continue
            print(f"  {r['name']:6s}({r['symbol']}) {r['close']:>9.1f}  1日{r['ret1_pct']:>6.2f}%  "
                  f"5日{r['ret5_pct']:>7.2f}%  21日{r['ret21_pct']:>7.2f}%  1年{r['ret252_pct'] or 0:>7.2f}%  "
                  f"近2年分位 {r['pct_in_2y']}%")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="个股消息面聚合（资讯/公告/股吧/商品期货）")
    ap.add_argument("code", help="6 位股票代码")
    ap.add_argument("--pages", type=int, default=2, help="资讯/公告翻页数（每页约 20 条）")
    ap.add_argument("--days", type=int, default=90, help="只保留最近 N 天")
    ap.add_argument("--only", default="news,notice,guba", help="news,notice,guba 组合")
    ap.add_argument("--futures", default="", help="相关期货，如 CU0,ZN0")
    ap.add_argument("--fut-days", type=int, default=400)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = build(a.code, a.pages, a.days, [x.strip() for x in a.only.split(",") if x.strip()],
                [x.strip() for x in a.futures.split(",") if x.strip()], a.fut_days)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print_text(res)


if __name__ == "__main__":
    main()
