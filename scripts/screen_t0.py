# -*- coding: utf-8 -*-
"""T0 选股筛选（基于 t0_fetch.py 产出的全市场快照缓存）。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\screen_t0.py --date 2026-12-18
  .venv\\Scripts\\python.exe scripts\\screen_t0.py --date 2026-12-18 --schemes A_高弹性活跃成长 --top 30
  .venv\\Scripts\\python.exe scripts\\screen_t0.py --date 2026-12-18 --out-dir experiments\\2026-12-21_t0-screening
  .venv\\Scripts\\python.exe scripts\\screen_t0.py --date 2026-12-18 --schemes-path scripts\\t0_schemes.yaml

默认数据缺失时会自动调用 t0_fetch.ensure_all 拉取并缓存。

指标口径:
  close / price       as_of 前复权收盘价
  pct_chg             as_of 当日涨跌幅 %
  amount_yi           as_of 成交额（亿元）
  turnover            as_of 换手率 %
  amp                 as_of 振幅 % = (high-low)/prev_close*100
  avg_amount_20       近 20 个交易日（含 as_of）日均成交额（亿元）
  avg_turnover_20     近 20 日平均换手率 %
  avg_amp_20          近 20 日平均振幅 %
  atr_20_pct          近 20 日 ATR / close %
  vol_ratio_5         as_of 成交量 / 前 5 日均量
  ma20 / ma60         20 / 60 日均线
  dev_ma20            close/ma20 - 1 %
  ret_5 / ret_20      近 5 / 20 日涨跌幅 %
  dd_from_high_60     close / 近 60 日最高价 - 1 %
  bars                窗口内交易日数（用于识别新股）
  pe_ttm              mcap / net_profit_ttm（net_profit_ttm <= 0 时为 NaN）
  pb                  close / bps
  mcap_yi             close * shares / 1e8，shares = net_profit / eps 估算
  roe_ttm             net_profit_ttm / (bps * shares) * 100（近似）
  roe_report          最新报告期净资产收益率（%）
  revenue_yoy / net_profit_yoy / gross_margin / debt_ratio  最新报告期基础面（%）
  eps / bps / ocf_ps / revenue_ttm / net_profit_ttm        基础面原始值

注意：A 股 T+1，这里说的「T0 股」是指适合用底仓做日内高抛低吸（做T）的股票，
筛选只做观察池，不构成投资建议；策略与回测按仓库约定后续再开展。

选股范围规则：只保留主板（沪市 60xxxx / 深市 00xxxx），剔除创业板、科创板、北交所。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import _common as common
import t0_fetch

DEFAULT_SCHEMES = Path(__file__).with_name("t0_schemes.yaml")
# 全局选股范围规则（2026-12-21 定）：只保留主板，后续选股需求同样只针对主板。
ALLOWED_BOARDS = ("主板",)

DISPLAY_COLUMNS = [
    ("rank", "排名"), ("code", "代码"), ("name", "名称"), ("board", "板块"),
    ("close", "收盘"), ("pct_chg", "当日%"), ("amount_yi", "成交额亿"),
    ("avg_amp_20", "20日振幅%"), ("avg_amount_20", "20日额亿"),
    ("avg_turnover_20", "20日换手%"), ("ret_20", "20日涨%"),
    ("dev_ma20", "离MA20%"), ("pe_ttm", "PE_TTM"), ("pb", "PB"),
    ("mcap_yi", "市值亿"), ("roe_ttm", "ROE_TTM%"), ("revenue_yoy", "营收同比%"),
    ("net_profit_yoy", "净利同比%"), ("gross_margin", "毛利率%"),
    ("debt_ratio", "负债率%"), ("score", "评分"),
]

# results.json / CSV 中输出的全部字段
EXPORT_COLUMNS = [
    "rank", "code", "name", "board", "industry", "trade_status", "bars",
    "close", "pct_chg", "high", "low", "amount_yi", "turnover", "amp",
    "avg_amp_20", "avg_amount_20", "avg_turnover_20", "atr_20_pct",
    "vol_ratio_5", "ma20", "ma60", "dev_ma20", "ret_5", "ret_20",
    "dd_from_high_60", "limit_up", "limit_down", "is_st", "is_new",
    "pe_ttm", "pb", "mcap_yi", "shares", "roe_ttm", "roe_report",
    "eps", "bps", "ocf_ps", "revenue", "revenue_ttm", "revenue_yoy",
    "net_profit", "net_profit_ttm", "net_profit_yoy", "gross_margin",
    "debt_ratio", "report_date", "announce_date", "score",
]


# ---------------------------------------------------------------------------
# 股票特征计算
# ---------------------------------------------------------------------------
def _nanmean_last(arr: np.ndarray, k: int) -> float:
    if len(arr) < k:
        return float("nan")
    seg = arr[-k:]
    if np.isnan(seg).all():
        return float("nan")
    return float(np.nanmean(seg))


def _one_stock(g: pd.DataFrame, as_of: str) -> dict | None:
    g = g.sort_values("date")
    if g.empty or str(g["date"].iloc[-1]) != as_of:
        return None  # as_of 当日无成交（停牌/新股/未上市）
    n = len(g)
    close = g["close"].to_numpy(dtype=float)
    high = g["high"].to_numpy(dtype=float)
    low = g["low"].to_numpy(dtype=float)
    volume = g["volume"].to_numpy(dtype=float)
    amount = g["amount"].to_numpy(dtype=float)
    turnover = g["turnover"].to_numpy(dtype=float)

    prev_close = np.empty(n)
    prev_close[0] = np.nan
    prev_close[1:] = close[:-1]
    amp = (high - low) / prev_close * 100
    tr = np.maximum.reduce([high - low, np.abs(high - prev_close), np.abs(low - prev_close)])

    pct_chg = (close[-1] / close[-2] - 1) * 100 if n >= 2 else float("nan")
    ma20 = float(np.mean(close[-20:])) if n >= 20 else float("nan")
    ma60 = float(np.mean(close[-60:])) if n >= 60 else float("nan")
    high_60 = float(np.max(high[-60:])) if n >= 60 else float("nan")

    def _r(expr):
        return float(expr)

    rec = {
        "symbol": str(g["symbol"].iloc[0]),
        "code": str(g["code"].iloc[0]),
        "bars": n,
        "close": _r(close[-1]),
        "high": _r(high[-1]),
        "low": _r(low[-1]),
        "pct_chg": _r(pct_chg),
        "amount_yi": _r(amount[-1] / 1e8),
        "turnover": _r(turnover[-1]),
        "amp": _r(amp[-1]),
        "avg_amount_20": _r(_nanmean_last(amount, 20) / 1e8),
        "avg_turnover_20": _r(_nanmean_last(turnover, 20)),
        "avg_amp_20": _r(_nanmean_last(amp, 20)),
        "atr_20_pct": _r(_nanmean_last(tr, 20) / close[-1] * 100) if n >= 20 else float("nan"),
        "vol_ratio_5": (float(volume[-1] / np.mean(volume[-6:-1]))
                        if n >= 6 and np.mean(volume[-6:-1]) > 0 else float("nan")),
        "ma20": ma20,
        "ma60": ma60,
        "dev_ma20": _r((close[-1] / ma20 - 1) * 100) if n >= 20 else float("nan"),
        "ret_5": _r((close[-1] / close[-6] - 1) * 100) if n >= 6 else float("nan"),
        "ret_20": _r((close[-1] / close[-21] - 1) * 100) if n >= 21 else float("nan"),
        "dd_from_high_60": _r((close[-1] / high_60 - 1) * 100) if n >= 60 and high_60 > 0 else float("nan"),
    }
    return rec


def _board_and_limits(symbol: str, name: str, pct_chg: float) -> tuple[str, float, bool, bool]:
    if symbol.startswith(("sh688", "sh689")):
        board, limit_pct = "科创板", 20.0
    elif symbol.startswith("sz30"):
        board, limit_pct = "创业板", 20.0
    elif symbol.startswith("bj"):
        board, limit_pct = "北交所", 30.0
    else:
        board, limit_pct = "主板", 10.0
    upper_name = str(name).upper()
    is_st = ("ST" in upper_name) or ("退" in str(name))
    if is_st and board == "主板":
        limit_pct = 5.0
    limit_up = bool(not math.isnan(pct_chg) and pct_chg >= limit_pct - 0.3)
    limit_down = bool(not math.isnan(pct_chg) and pct_chg <= -(limit_pct - 0.3))
    return board, limit_pct, limit_up, limit_down


def build_features(daily: pd.DataFrame, universe: pd.DataFrame,
                   fundamentals: pd.DataFrame, as_of: str) -> pd.DataFrame:
    daily = daily[daily["date"].astype(str) <= as_of]
    records = []
    for _, g in daily.groupby("code", sort=False, dropna=False):
        rec = _one_stock(g, as_of)
        if rec is not None:
            records.append(rec)
    feat = pd.DataFrame(records)
    if feat.empty:
        return feat

    feat = feat.merge(universe[["code", "name", "trade_status"]], on="code", how="inner")

    board_limit = [
        _board_and_limits(s, n, p)
        for s, n, p in zip(feat["symbol"], feat["name"], feat["pct_chg"])
    ]
    feat["board"] = [x[0] for x in board_limit]
    feat["limit_pct"] = [x[1] for x in board_limit]
    feat["limit_up"] = [x[2] for x in board_limit]
    feat["limit_down"] = [x[3] for x in board_limit]
    feat["is_st"] = [("ST" in str(n).upper()) or ("退" in str(n)) for n in feat["name"]]
    first_char = feat["name"].astype(str).str[:1]
    feat["is_new"] = (feat["bars"] < 60) | first_char.isin(["N", "C"])

    fund_drop = [c for c in ("name",) if c in fundamentals.columns]
    feat = feat.merge(fundamentals.drop(columns=fund_drop), on="code", how="left")

    # 估值与 TTM 指标（总股本近似估算）
    eps = pd.to_numeric(feat.get("eps"), errors="coerce") if "eps" in feat else np.nan
    net_profit = pd.to_numeric(feat.get("net_profit"), errors="coerce") if "net_profit" in feat else np.nan
    bps = pd.to_numeric(feat.get("bps"), errors="coerce") if "bps" in feat else np.nan
    np_ttm = pd.to_numeric(feat.get("net_profit_ttm"), errors="coerce") if "net_profit_ttm" in feat else np.nan

    shares = pd.Series(np.nan, index=feat.index, dtype=float)
    valid = eps.notna() & net_profit.notna() & (eps != 0)
    shares.loc[valid] = net_profit.loc[valid] / eps.loc[valid]
    shares.loc[(shares <= 1e5) | (shares > 1e12)] = np.nan
    feat["shares"] = shares
    feat["mcap_yi"] = feat["close"] * shares / 1e8
    feat["pe_ttm"] = np.where(
        (np_ttm > 0) & feat["mcap_yi"].notna() & (feat["mcap_yi"] > 0),
        feat["mcap_yi"] * 1e8 / np_ttm, np.nan)
    feat["pb"] = np.where(bps > 0, feat["close"] / bps, np.nan)
    feat["roe_ttm"] = np.where(
        (bps > 0) & (shares > 0) & feat["mcap_yi"].notna(),
        np_ttm / (bps * shares) * 100, np.nan)

    feat = feat.replace([np.inf, -np.inf], np.nan).reset_index(drop=True)
    return feat


# ---------------------------------------------------------------------------
# 方案、筛选与打分
# ---------------------------------------------------------------------------
def load_schemes(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_SCHEMES
    with open(p, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    schemes = data.get("schemes", data)
    if not isinstance(schemes, dict):
        raise ValueError(f"方案文件格式错误（应为 schemes 映射）: {p}")
    return schemes


def apply_filters(df: pd.DataFrame, filters: dict) -> pd.Series:
    m = pd.Series(True, index=df.index)
    if filters.get("exclude_st", True):
        m &= ~df["is_st"]
    if filters.get("exclude_suspended", True):
        m &= df["trade_status"] == 1
    if filters.get("exclude_limit", True):
        m &= ~df["limit_up"] & ~df["limit_down"]
    if filters.get("exclude_new", True):
        m &= ~df["is_new"]
    if "min_bars" in filters:
        m &= df["bars"] >= filters["min_bars"]
    # 全局规则：选股范围只保留主板（沪市 60xxxx / 深市 00xxxx）
    m &= df["board"].isin(ALLOWED_BOARDS)
    if "boards" in filters:
        # 方案里的 boards 只能在主板范围内进一步收窄
        m &= df["board"].isin(filters["boards"])
    if filters.get("close_above_ma20"):
        m &= df["close"] > df["ma20"]
    if filters.get("close_above_ma60"):
        m &= df["close"] > df["ma60"]

    alias = {"price": "close", "mcap": "mcap_yi"}
    for key, val in filters.items():
        if key.endswith("_min"):
            col = alias.get(key[:-4], key[:-4])
            if col in df.columns:
                m &= df[col] >= val
        elif key.endswith("_max"):
            col = alias.get(key[:-4], key[:-4])
            if col in df.columns:
                m &= df[col] <= val
    return m


def score_candidates(df: pd.DataFrame, score_spec: list | None) -> pd.Series:
    score = pd.Series(0.0, index=df.index, dtype=float)
    if not score_spec or df.empty:
        return score
    total_w = 0.0
    for item in score_spec:
        if isinstance(item, str):
            metric, weight, higher = item, 1.0, True
        else:
            metric = item["metric"]
            weight = float(item.get("weight", 1.0))
            higher = bool(item.get("higher_is_better", True))
        if metric not in df.columns:
            print(f"[warn] 打分指标不存在，已跳过: {metric}", file=sys.stderr)
            continue
        rank = df[metric].rank(pct=True, ascending=higher, na_option="keep").fillna(0.5)
        score += rank * weight
        total_w += weight
    if total_w > 0:
        score = score / total_w * 100
    return score


def run_scheme(feat: pd.DataFrame, scheme: dict) -> pd.DataFrame:
    mask = apply_filters(feat, scheme.get("filters", {}))
    out = feat.loc[mask].copy()
    out["score"] = score_candidates(out, scheme.get("score"))
    out = out.sort_values(["score", "avg_amount_20"], ascending=False).reset_index(drop=True)
    out.insert(0, "rank", np.arange(1, len(out) + 1))
    return out


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
def _fmt(v, nd: int = 2) -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v))):
        return "-"
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    if isinstance(v, bool) or isinstance(v, np.bool_):
        return "是" if v else "否"
    return f"{float(v):.{nd}f}"


def _print_table(df: pd.DataFrame, top: int) -> None:
    cols = DISPLAY_COLUMNS
    head = df.head(top)
    rows = []
    for _, r in head.iterrows():
        row = []
        for key, _label in cols:
            v = r.get(key)
            if key in ("code",):
                row.append(str(v))
            elif key in ("name",):
                row.append(str(v))
            elif key in ("board",):
                row.append(str(v))
            else:
                row.append(_fmt(v))
        rows.append(row)
    view = pd.DataFrame(rows, columns=[label for _, label in cols])
    pd.set_option("display.width", 260)
    pd.set_option("display.max_columns", None)
    pd.set_option("display.max_colwidth", 16)
    print(view.to_string(index=False))


def _records(df: pd.DataFrame) -> list[dict]:
    out = []
    for rec in df.to_dict(orient="records"):
        clean = {}
        for k, v in rec.items():
            if isinstance(v, (np.integer,)):
                v = int(v)
            elif isinstance(v, (np.floating,)):
                v = None if pd.isna(v) else float(v)
            elif isinstance(v, float) and pd.isna(v):
                v = None
            elif isinstance(v, (np.bool_,)):
                v = bool(v)
            clean[k] = v
        out.append(clean)
    return out


def main(argv=None) -> None:
    common.init_console()
    parser = argparse.ArgumentParser(description="T0 选股筛选（基于全市场快照缓存）")
    parser.add_argument("--date", required=True, help="筛选基准交易日 YYYY-MM-DD（如 2026-12-18）")
    parser.add_argument("--lookback-days", type=int, default=200,
                        help="日线缓存回溯自然日（默认 200）")
    parser.add_argument("--schemes", default="",
                        help="只跑指定方案（逗号分隔的方案名或编号前缀，如 A,B 或 A_高弹性活跃成长）")
    parser.add_argument("--schemes-path", default=None, help="方案 YAML 路径（默认 scripts/t0_schemes.yaml）")
    parser.add_argument("--top", type=int, default=20, help="每个方案显示前 N 只（默认 20）")
    parser.add_argument("--out-dir", default=None,
                        help="输出目录：写各方案候选 CSV 与 results.json")
    parser.add_argument("--no-fetch", action="store_true", help="只用已有缓存，不联网补数据")
    args = parser.parse_args(argv)
    as_of = common.norm_date(args.date)

    try:
        if not args.no_fetch:
            t0_fetch.ensure_all(as_of, lookback_days=args.lookback_days)
        daily = t0_fetch._read_csv(t0_fetch.daily_cache_path(as_of, args.lookback_days))
        universe = t0_fetch._read_csv(t0_fetch.universe_cache_path(as_of))
        fundamentals = t0_fetch._read_csv(t0_fetch.fundamental_cache_path(as_of))
    except Exception as exc:  # noqa: BLE001
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)

    feat = build_features(daily, universe, fundamentals, as_of)
    if feat.empty:
        print(f"无可用数据（as_of={as_of}）", file=sys.stderr)
        raise SystemExit(1)

    schemes = load_schemes(args.schemes_path)
    selected = list(schemes.keys())
    if args.schemes:
        wanted = [s.strip() for s in args.schemes.split(",") if s.strip()]
        selected = [k for k in schemes
                    if k in wanted or k[:1] in wanted or k.split("_")[0] in wanted]

    print(f"\n=== T0 选股筛选  as_of={as_of}  全市场 {len(feat)} 只 ===")
    results = {
        "as_of": as_of,
        "universe_count": int(len(feat)),
        "data_snapshot": {
            "daily_cache": t0_fetch.daily_cache_path(as_of, args.lookback_days).name,
            "universe_cache": t0_fetch.universe_cache_path(as_of).name,
            "fundamental_cache": t0_fetch.fundamental_cache_path(as_of).name,
            "report_date": t0_fetch.latest_report_date(as_of),
        },
        "schemes": {},
    }

    out_dir = Path(args.out_dir) if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    for key in selected:
        scheme = schemes[key]
        cand = run_scheme(feat, scheme)
        print(f"\n--- [{key}] {scheme.get('title', '')} ({scheme.get('style', '')}) "
              f"候选 {len(cand)} 只 ---")
        if cand.empty:
            print("(无满足条件的股票)")
        else:
            _print_table(cand, args.top)
        results["schemes"][key] = {
            "title": scheme.get("title", ""),
            "style": scheme.get("style", ""),
            "description": scheme.get("description", ""),
            "filters": scheme.get("filters", {}),
            "score": scheme.get("score", []),
            "candidate_count": int(len(cand)),
            "top": _records(cand.head(args.top)[EXPORT_COLUMNS]),
        }
        if out_dir:
            csv_cols = [c for c in EXPORT_COLUMNS if c in cand.columns]
            cand[csv_cols].to_csv(out_dir / f"{key}_candidates.csv", index=False,
                                  encoding="utf-8-sig")
            print(f"已保存 {key} 全部候选 -> {out_dir / (key + '_candidates.csv')}")

    if out_dir:
        (out_dir / "results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8")
        print(f"\n已保存汇总 -> {out_dir / 'results.json'}")


if __name__ == "__main__":
    main()
