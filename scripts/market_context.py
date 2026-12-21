# -*- coding: utf-8 -*-
"""大盘 / 板块 / 池内宽度上下文（盘前或盘中央行数据），供 T0 计划与实验脚本复用。

数据渠道（均已实测可用，按顺序回退）:
  1) 腾讯 ifzq 日线   https://web.ifzq.gtimg.cn/appstock/app/fqkline/get   —— 主渠道，支持宽基/中证行业/国证主题指数
  2) 新浪 K 线        quotes.sina.cn ... getKLineData                      —— 备用
  3) 腾讯实时快照     https://qt.gtimg.cn/q=<sym>,<sym>...                  —— 盘中取今日缺口（批量，一次请求）
不可用渠道（记录在此避免重复踩坑）: 东方财富 push2his / push2 / 中证指数官网（SSL 被拦）、
申万行业指数（腾讯无 sh801050 数据）、akshare 的 *_em 系列（走东财）。

用法（仓库根目录）:
  .venv/bin/python scripts/market_context.py                      # 最近交易日的市场状态
  .venv/bin/python scripts/market_context.py --now                # 叠加实时快照，算今日各指数缺口
  .venv/bin/python scripts/market_context.py --end 2026-12-21 --json
  .venv/bin/python scripts/market_context.py --groups 宽基,中证行业 --pool
"""
from __future__ import annotations

import argparse
import datetime as dt
import json

import pandas as pd
import requests

import _common as common

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
RT_URL = "https://qt.gtimg.cn/q="
TX_KLINE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
SINA_KLINE = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"

# 指数清单：宽基 / 中证一级与全指行业 / 相关主题（代码均已验证腾讯可取）
INDICES = {
    "宽基": {
        "sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
        "sh000300": "沪深300", "sh000905": "中证500", "sh000852": "中证1000",
    },
    "中证行业": {
        "sh000819": "中证有色金属", "sh000823": "中证800有色", "sh000987": "全指材料",
        "sh000988": "全指工业", "sh000993": "全指信息技术", "sh000989": "全指可选消费",
        "sh000990": "全指主要消费", "sh000991": "全指医药", "sh000992": "全指金融",
        "sh000986": "全指能源",
    },
    "主题": {
        "sh000813": "细分化工", "sz399971": "中证传媒", "sz399976": "新能源车", "sz399811": "中证电池",
    },
}
# 池内 13 只所属的板块映射（用于「这只票的板块是谁」）
POOL_SECTOR = {
    "000969": "sh000819", "000960": "sh000819", "002532": "sh000819", "600711": "sh000819",
    "601168": "sh000819", "603799": "sh000819", "600988": "sh000819",
    "002156": "sh000993", "002241": "sh000993", "600563": "sh000993",
    "002517": "sz399971", "002558": "sz399971", "601233": "sh000813",
}


# ---------------------------------------------------------------- 取数
def _sina_daily(sym: str, n: int = 320) -> pd.DataFrame:
    r = requests.get(SINA_KLINE, params={"symbol": sym, "scale": 240, "ma": "no", "datalen": n},
                     headers=UA, timeout=10)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError(f"新浪返回异常: {str(data)[:120]}")
    df = pd.DataFrame(data)[["day", "open", "high", "low", "close", "volume"]]
    return df.rename(columns={"day": "date"})


def _tx_daily(sym: str, n: int = 320) -> pd.DataFrame:
    r = requests.get(TX_KLINE, params={"param": f"{sym},day,,,{n},qfq"}, headers=UA, timeout=10)
    r.raise_for_status()
    d = (r.json().get("data") or {}).get(sym) or {}
    rows = d.get("qfqday") or d.get("day") or []
    if not rows:
        raise RuntimeError(f"腾讯无数据: {sym}")
    # 腾讯顺序: date, open, close, high, low, volume
    df = pd.DataFrame([x[:6] for x in rows], columns=["date", "open", "close", "high", "low", "volume"])
    return df[["date", "open", "high", "low", "close", "volume"]]


def load_index(sym: str, end: str, start: str | None = None, refresh: bool = False) -> tuple[pd.DataFrame, str]:
    """指数日线（缓存优先）。返回 (df, origin)。"""
    start = start or (dt.date.fromisoformat(end) - dt.timedelta(days=420)).isoformat()

    def fetch() -> pd.DataFrame:
        try:
            return _tx_daily(sym)
        except Exception:
            return _sina_daily(sym)

    df, origin = common.load_cached_or_fetch("a", sym, "index_daily", "none", start, end, fetch,
                                             "腾讯 ifzq / 新浪 K线", refresh=refresh)
    df = df.sort_values("date").reset_index(drop=True)
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df, origin


def realtime(syms: list[str]) -> dict:
    """腾讯实时快照（批量，一次请求）：name / price / prev_close / open / pct。"""
    if not syms:
        return {}
    r = requests.get(RT_URL + ",".join(syms), headers=UA, timeout=10)
    r.encoding = "gbk"
    out = {}
    for seg in r.text.split(";"):
        if "=" not in seg:
            continue
        key, val = seg.split("=", 1)
        sym = key.split("_")[-1].strip()
        f = val.strip().strip('"').split("~")
        if len(f) < 6:
            continue
        try:
            price, prev, op = float(f[3]), float(f[4]), float(f[5])
        except ValueError:
            continue
        out[sym] = {"name": f[1], "price": price, "prev_close": prev, "open": op,
                    "gap_pct": round((op / prev - 1) * 100, 2) if prev else None}
    return out


# ---------------------------------------------------------------- 指标
def index_state(df: pd.DataFrame, name: str, sym: str) -> dict:
    d = df.dropna(subset=["close"]).copy()
    d["ret1"] = d["close"].pct_change() * 100
    d["gap"] = (d["open"] / d["close"].shift(1) - 1) * 100
    d["mom5"] = (d["close"] / d["close"].shift(5) - 1) * 100
    d["mom20"] = (d["close"] / d["close"].shift(20) - 1) * 100
    d["dd20"] = (d["close"] / d["close"].rolling(20).max() - 1) * 100
    last = d.iloc[-1]
    return {"symbol": sym, "name": name, "date": str(last["date"]),
            "close": round(float(last["close"]), 2),
            "ret1_pct": round(float(last["ret1"]), 2) if pd.notna(last["ret1"]) else None,
            "gap_pct": round(float(last["gap"]), 2) if pd.notna(last["gap"]) else None,
            "mom5_pct": round(float(last["mom5"]), 2) if pd.notna(last["mom5"]) else None,
            "mom20_pct": round(float(last["mom20"]), 2) if pd.notna(last["mom20"]) else None,
            "dd20_pct": round(float(last["dd20"]), 2) if pd.notna(last["dd20"]) else None}


def pool_breadth(end: str) -> dict:
    """13 只重点股前一交易日的涨跌家数与平均涨跌（读日线缓存，缺失就跳过）。"""
    wl_path = common.ROOT / "state" / "t0_focus_watchlist.csv"
    if not wl_path.exists():
        return {}
    wl = pd.read_csv(wl_path, encoding="utf-8-sig")
    rets, miss = [], []
    for code in wl["code"].astype(str).str.zfill(6):
        sym = common.normalize_symbol(code)
        path = common.find_covering_cache("a", sym, "daily", "qfq", end, end)
        if path is None:
            miss.append(code)
            continue
        d = pd.read_csv(path)
        d["date"] = d["date"].astype(str).str[:10]
        d = d[d["date"] <= end].tail(2)
        if len(d) == 2:
            rets.append(float(d["close"].iloc[-1] / d["close"].iloc[-2] - 1) * 100)
    if not rets:
        return {"missing": miss}
    s = pd.Series(rets)
    return {"n": int(len(s)), "up": int((s > 0).sum()), "down": int((s < 0).sum()),
            "mean_pct": round(float(s.mean()), 2),
            "median_pct": round(float(s.median()), 2),
            "breadth_pct": round(float((s > 0).mean() * 100), 1),
            "missing": miss}


def alerts(idxs: list[dict], breadth: dict) -> list[str]:
    """把「会影响当日 T0 纪律」的极端状态翻译成人话。"""
    out = []
    sh = next((x for x in idxs if x["symbol"] == "sh000001"), None)
    if sh:
        if sh["ret1_pct"] is not None and sh["ret1_pct"] <= -1.5:
            out.append(f"上证前一日 {sh['ret1_pct']:+.2f}%：按 2026-12-21 归因实验，次日**低开不做多T（或半仓）**")
        if sh["mom5_pct"] is not None and sh["mom5_pct"] <= -3:
            out.append(f"上证 5 日 {sh['mom5_pct']:+.2f}%：短期趋势偏弱，缺口反T 优先于低开修复")
        if sh["dd20_pct"] is not None and sh["dd20_pct"] <= -5:
            out.append(f"上证距 20 日高点 {sh['dd20_pct']:+.2f}%：防守档，单票仓位减半")
    if breadth.get("breadth_pct") is not None:
        if breadth["breadth_pct"] <= 25:
            out.append(f"池内宽度 {breadth['breadth_pct']}%（{breadth['up']}/{breadth['n']} 上涨）：个股分化偏弱，当日只做最强 1~2 只")
        elif breadth["breadth_pct"] >= 80:
            out.append(f"池内宽度 {breadth['breadth_pct']}%：普遍走强，区间正T 的阻力位容易一次打穿，卖单可上调 0.5%")
    return out


def build(end: str | None = None, groups: list[str] | None = None, with_pool: bool = False,
          now: bool = False, refresh: bool = False) -> dict:
    end = common.norm_date(end) if end else common.today()
    groups = groups or list(INDICES)
    syms = [s for g in groups if g in INDICES for s in INDICES[g]]
    idxs, origins = [], {}
    for g in groups:
        for sym, name in INDICES.get(g, {}).items():
            try:
                df, origin = load_index(sym, end, refresh=refresh)
                if df.empty:
                    continue
                st = index_state(df, name, sym)
                st["group"] = g
                idxs.append(st)
                origins[sym] = origin
            except Exception as exc:
                idxs.append({"symbol": sym, "name": name, "group": g, "error": f"{type(exc).__name__}: {exc}"})
    rt = realtime(syms) if now else {}
    for st in idxs:
        r = rt.get(st["symbol"])
        if r:
            st["now"] = {"price": r["price"], "open": r["open"], "gap_pct": r["gap_pct"]}
    breadth = pool_breadth(end) if with_pool else {}
    return {"end": end, "now": bool(now), "indices": idxs, "pool": breadth,
            "alerts": alerts([x for x in idxs if "error" not in x], breadth),
            "origins": origins}


def print_text(res: dict) -> None:
    print(f"市场上下文  基准日 {res['end']}" + ("（含实时缺口）" if res["now"] else ""))
    for g in dict.fromkeys(x.get("group") for x in res["indices"]):
        rows = [x for x in res["indices"] if x.get("group") == g]
        print(f"\n[{g}]")
        print(f"  {'指数':12s} {'代码':9s} {'收盘':>9s} {'前日%':>7s} {'5日%':>7s} {'20日%':>7s} {'距20日高%':>9s}"
              + ("  今日缺口%" if res["now"] else ""))
        for x in rows:
            if "error" in x:
                print(f"  {x['name']:12s} {x['symbol']:9s} 取数失败 {x['error'][:40]}")
                continue
            line = (f"  {x['name']:12s} {x['symbol']:9s} {x['close']:9.2f} {x['ret1_pct'] or 0:7.2f} "
                    f"{x['mom5_pct'] or 0:7.2f} {x['mom20_pct'] or 0:7.2f} {x['dd20_pct'] or 0:9.2f}")
            if res["now"]:
                gap = (x.get("now") or {}).get("gap_pct")
                line += f"  {gap:9.2f}" if gap is not None else "       n/a"
            print(line)
    p = res.get("pool") or {}
    if p.get("n"):
        print(f"\n[池内宽度] {p['up']} 涨 / {p['down']} 跌，平均 {p['mean_pct']:+.2f}%，宽度 {p['breadth_pct']}%"
              + (f"（缺 {len(p['missing'])} 只缓存）" if p.get("missing") else ""))
    if res["alerts"]:
        print("\n[纪律提示]")
        for a in res["alerts"]:
            print("  - " + a)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="大盘/板块/池内宽度上下文")
    ap.add_argument("--end", help="基准日 YYYY-MM-DD，默认今天")
    ap.add_argument("--groups", default="宽基,中证行业", help="宽基 / 中证行业 / 主题，逗号分隔")
    ap.add_argument("--pool", action="store_true", help="附带 13 只重点股的池内宽度（读日线缓存）")
    ap.add_argument("--now", action="store_true", help="叠加腾讯实时快照，计算今日缺口")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--refresh", action="store_true", help="忽略缓存强制重拉")
    a = ap.parse_args(argv)
    groups = [g.strip() for g in a.groups.split(",") if g.strip()]
    res = build(a.end, groups, with_pool=a.pool, now=a.now, refresh=a.refresh)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print_text(res)


if __name__ == "__main__":
    main()
