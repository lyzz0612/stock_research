# -*- coding: utf-8 -*-
"""T0 选股「二次筛选」与 4 方案交集。

流程（沿用 t0_schemes.yaml 的同一套筛选规则，默认仍只保留主板）:
  1. 在较早的基准日（如半年前的 2026-06-18）跑 4 套方案，得到「半年前筛选后的股票」池；
  2. 取这个池的并集，用较新的基准日（如 2026-12-18）数据、同一套方案再筛一次（二次筛选）；
  3. 计算 4 套方案的交集（半年前、二次筛选、以及较新基准日全市场）。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\t0_rescreen.py --base-date 2026-06-18 --date 2026-12-18
  .venv\\Scripts\\python.exe scripts\\t0_rescreen.py --base-date 2026-06-18 --date 2026-12-18 --no-fetch
  .venv\\Scripts\\python.exe scripts\\t0_rescreen.py --base-date 2026-06-18 --date 2026-12-18 --out-dir experiments\\2026-12-21_t0-rescreen-halfyear

输出:
  - 终端：各方案候选数、同方案保留数、4 方案交集与 Top 列表；
  - 集合分析：多方案交集（同时通过 ≥2/≥3/4 个方案）、两时点同一方案交集、
    两时点方案合集交集及其差集（跨方案留存）；
  - --out-dir 下：base_union_candidates.csv、rescreen_*_candidates.csv、
    base/rescreen/current_full_4way_intersection.csv、
    both_dates_any_scheme.csv、same_scheme_both_dates.csv、cross_scheme_both_dates.csv、
    multi_scheme_H_ge2.csv、multi_scheme_L_ge2.csv、multi_scheme_both_dates_ge2.csv、results.json。

集合定义:
  both_dates_any_scheme   = (半年前任意方案通过) ∩ (较新基准日任意方案通过)
  same_scheme_both_dates  = ∪_方案 (半年前该方案通过 ∩ 较新基准日该方案通过)
  cross_scheme_both_dates = both_dates_any_scheme − same_scheme_both_dates（跨方案留存）
  multi_scheme_*_ge2      = 同一基准日同时通过 ≥2 个方案
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import _common as common
import screen_t0 as st
import t0_fetch

# 组合/交集表的输出列
UNION_EXPORT_BASE = [
    "rank", "code", "name", "board", "industry", "close", "pct_chg",
    "avg_amp_20", "avg_amount_20", "avg_turnover_20", "ret_20", "dev_ma20",
    "pe_ttm", "pb", "mcap_yi", "roe_ttm", "revenue_yoy", "net_profit_yoy",
    "gross_margin", "debt_ratio", "pass_count", "best_score", "schemes",
]


def _load_features(as_of: str, lookback_days: int, no_fetch: bool) -> pd.DataFrame:
    if not no_fetch:
        t0_fetch.ensure_all(as_of, lookback_days=lookback_days)
    daily = t0_fetch._read_csv(t0_fetch.daily_cache_path(as_of, lookback_days))
    universe = t0_fetch._read_csv(t0_fetch.universe_cache_path(as_of))
    fundamentals = t0_fetch._read_csv(t0_fetch.fundamental_cache_path(as_of))
    return st.build_features(daily, universe, fundamentals, as_of)


def _run_all(feat: pd.DataFrame, schemes: dict) -> dict[str, pd.DataFrame]:
    return {key: st.run_scheme(feat, scheme) for key, scheme in schemes.items()}


def _collect(feat: pd.DataFrame, runs: dict[str, pd.DataFrame],
             codes: set[str] | None = None) -> pd.DataFrame:
    """把多方案结果合成一张表：每只股票一行，带 in_* / score_* / pass_count / schemes。"""
    score_map = {k: dict(zip(d["code"], d["score"])) for k, d in runs.items()}
    if codes is None:
        codes = set().union(*[set(d["code"]) for d in runs.values()]) if runs else set()
    codes = sorted(codes)
    if not codes:
        return pd.DataFrame()
    idx = feat.set_index("code")
    rows = []
    for code in codes:
        if code not in idx.index:
            continue
        rec = idx.loc[code].to_dict()
        rec["code"] = code
        passed = [k for k in runs if code in score_map[k]]
        rec["pass_count"] = len(passed)
        rec["schemes"] = ",".join(k[0] for k in passed)
        rec["best_score"] = max(score_map[k][code] for k in passed)
        for k in runs:
            rec[f"in_{k[0]}"] = code in score_map[k]
            rec[f"score_{k[0]}"] = score_map[k].get(code, np.nan)
        rows.append(rec)
    df = pd.DataFrame(rows)
    df = df.sort_values(["pass_count", "best_score"], ascending=False).reset_index(drop=True)
    df.insert(0, "rank", np.arange(1, len(df) + 1))
    return df


def _intersection(feat: pd.DataFrame, runs: dict[str, pd.DataFrame]) -> set[str]:
    if not runs:
        return set()
    return set.intersection(*[set(d["code"]) for d in runs.values()])


def _print_scheme_table(df: pd.DataFrame, top: int) -> None:
    if df.empty:
        print("(无满足条件的股票)")
        return
    st._print_table(df, top)


def _print_union_table(df: pd.DataFrame, top: int) -> None:
    if df.empty:
        print("(无)")
        return
    cols = [c for c in UNION_EXPORT_BASE if c in df.columns]
    view = df.head(top)[cols].copy()
    for c in ("close", "pct_chg", "avg_amp_20", "avg_amount_20", "avg_turnover_20",
              "ret_20", "dev_ma20", "pe_ttm", "pb", "mcap_yi", "roe_ttm",
              "revenue_yoy", "net_profit_yoy", "gross_margin", "debt_ratio", "best_score"):
        if c in view.columns:
            view[c] = view[c].map(lambda v: "-" if pd.isna(v) else f"{float(v):.2f}")
    pd.set_option("display.width", 260)
    pd.set_option("display.max_columns", None)
    pd.set_option("display.max_colwidth", 20)
    print(view.to_string(index=False))


def _export(df: pd.DataFrame, path: Path) -> None:
    all_cols = UNION_EXPORT_BASE + [
        "in_A", "in_B", "in_C", "in_D", "score_A", "score_B", "score_C", "score_D",
    ]
    if df.empty:
        pd.DataFrame(columns=UNION_EXPORT_BASE).to_csv(path, index=False, encoding="utf-8-sig")
        return
    cols = [c for c in all_cols if c in df.columns]
    df[cols].to_csv(path, index=False, encoding="utf-8-sig")


MEMBERSHIP_COLUMNS = [
    "rank", "code", "name", "board", "industry", "schemes_H", "schemes_L",
    "same_scheme", "pass_count_H", "pass_count_L",
    "close", "avg_amp_20", "avg_amount_20", "avg_turnover_20", "ret_20",
    "dev_ma20", "pe_ttm", "pb", "mcap_yi", "roe_ttm", "revenue_yoy",
    "net_profit_yoy", "gross_margin", "debt_ratio",
]


def _membership_table(codes, feat_h: pd.DataFrame, feat_l: pd.DataFrame,
                      base_sets: dict, cur_full_sets: dict, schemes: dict) -> pd.DataFrame:
    """集合成员表：展示每只股票在两个基准日各自通过的方案与当前指标。"""
    if not codes:
        return pd.DataFrame()
    idx_h = feat_h.set_index("code")
    idx_l = feat_l.set_index("code")
    rows = []
    for c in sorted(codes):
        if c in idx_l.index:
            src = idx_l
        elif c in idx_h.index:
            src = idx_h
        else:
            continue
        r = src.loc[c]
        h = [k[0] for k in schemes if c in base_sets[k]]
        l = [k[0] for k in schemes if c in cur_full_sets[k]]
        same = [k[0] for k in schemes if c in base_sets[k] and c in cur_full_sets[k]]
        rows.append({
            "code": c, "name": r.get("name"), "board": r.get("board"),
            "industry": r.get("industry"),
            "schemes_H": ",".join(h), "schemes_L": ",".join(l),
            "same_scheme": ",".join(same),
            "pass_count_H": len(h), "pass_count_L": len(l),
            "close": r.get("close"), "avg_amp_20": r.get("avg_amp_20"),
            "avg_amount_20": r.get("avg_amount_20"),
            "avg_turnover_20": r.get("avg_turnover_20"),
            "ret_20": r.get("ret_20"), "dev_ma20": r.get("dev_ma20"),
            "pe_ttm": r.get("pe_ttm"), "pb": r.get("pb"),
            "mcap_yi": r.get("mcap_yi"), "roe_ttm": r.get("roe_ttm"),
            "revenue_yoy": r.get("revenue_yoy"),
            "net_profit_yoy": r.get("net_profit_yoy"),
            "gross_margin": r.get("gross_margin"), "debt_ratio": r.get("debt_ratio"),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.sort_values(["pass_count_L", "pass_count_H", "code"],
                        ascending=[False, False, True]).reset_index(drop=True)
    df.insert(0, "rank", np.arange(1, len(df) + 1))
    return df


def _export_membership(df: pd.DataFrame, path: Path) -> None:
    if df.empty:
        pd.DataFrame(columns=MEMBERSHIP_COLUMNS).to_csv(path, index=False, encoding="utf-8-sig")
        return
    cols = [c for c in MEMBERSHIP_COLUMNS if c in df.columns]
    df[cols].to_csv(path, index=False, encoding="utf-8-sig")


def _print_membership(df: pd.DataFrame, top: int) -> None:
    if df.empty:
        print("(无)")
        return
    cols = ["rank", "code", "name", "schemes_H", "schemes_L", "same_scheme",
            "pass_count_H", "pass_count_L"]
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", None)
    print(df.head(top)[[c for c in cols if c in df.columns]].to_string(index=False))


def _snapshot_info(as_of: str, lookback_days: int) -> dict:
    return {
        "as_of": as_of,
        "daily_cache": t0_fetch.daily_cache_path(as_of, lookback_days).name,
        "universe_cache": t0_fetch.universe_cache_path(as_of).name,
        "fundamental_cache": t0_fetch.fundamental_cache_path(as_of).name,
        "report_date": t0_fetch.latest_report_date(as_of),
    }


def main(argv=None) -> None:
    common.init_console()
    parser = argparse.ArgumentParser(description="T0 选股二次筛选与 4 方案交集")
    parser.add_argument("--base-date", required=True, help="较早基准日 YYYY-MM-DD（如半年前 2026-06-18）")
    parser.add_argument("--date", required=True, help="较新基准日 YYYY-MM-DD（如 2026-12-18）")
    parser.add_argument("--lookback-days", type=int, default=200, help="日线缓存回溯自然日（默认 200）")
    parser.add_argument("--schemes-path", default=None, help="方案 YAML 路径（默认 scripts/t0_schemes.yaml）")
    parser.add_argument("--top", type=int, default=10, help="每个方案显示前 N 只（默认 10）")
    parser.add_argument("--out-dir", default=None, help="输出目录：写 CSV 与 results.json")
    parser.add_argument("--no-fetch", action="store_true", help="只用已有缓存，不联网补数据")
    parser.add_argument("--workers", type=int, default=12, help="抓数并发（仅联网时使用）")
    args = parser.parse_args(argv)

    base_date = common.norm_date(args.base_date)
    cur_date = common.norm_date(args.date)
    schemes = st.load_schemes(args.schemes_path)

    try:
        if not args.no_fetch:
            t0_fetch.ensure_all(base_date, lookback_days=args.lookback_days, workers=args.workers)
            t0_fetch.ensure_all(cur_date, lookback_days=args.lookback_days, workers=args.workers)
        base_feat = _load_features(base_date, args.lookback_days, no_fetch=True)
        cur_feat = _load_features(cur_date, args.lookback_days, no_fetch=True)
    except Exception as exc:  # noqa: BLE001
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)

    base_runs = _run_all(base_feat, schemes)
    base_sets = {k: set(d["code"]) for k, d in base_runs.items()}
    base_union = set().union(*base_sets.values()) if base_sets else set()
    base_union_df = _collect(base_feat, base_runs)
    base_inter = _intersection(base_feat, base_runs)

    cur_full_runs = _run_all(cur_feat, schemes)
    cur_full_sets = {k: set(d["code"]) for k, d in cur_full_runs.items()}
    cur_full_inter = _intersection(cur_feat, cur_full_runs)

    # 二次筛选：只保留半年前选出的股票池，在较新基准日上跑同一套方案
    pool = cur_feat[cur_feat["code"].isin(base_union)].copy()
    second_runs = _run_all(pool, schemes)
    second_sets = {k: set(d["code"]) for k, d in second_runs.items()}
    second_union = set().union(*second_sets.values()) if second_sets else set()
    second_union_df = _collect(pool, second_runs)
    second_inter = _intersection(pool, second_runs)

    print(f"\n=== T0 二次筛选  base={base_date} -> date={cur_date} ===")
    print(f"基准日全市场 {len(base_feat)} 只；较新基准日全市场 {len(cur_feat)} 只；"
          f"半年前筛选池（并集）{len(base_union)} 只\n")

    print(f"--- [{base_date}] 各方案候选 ---")
    base_summary = {}
    for key in schemes:
        cand = base_runs[key]
        base_summary[key] = int(len(cand))
        print(f"[{key}] 候选 {len(cand)} 只")
        _print_scheme_table(cand, args.top)
    print(f"半年前筛选池（并集）: {len(base_union)} 只；4 方案交集: {len(base_inter)} 只"
          + (f" -> {sorted(base_inter)}" if base_inter else "（空）"))

    print(f"\n--- [{cur_date}] 对半年前筛选池做二次筛选 ---")
    second_summary = {}
    for key in schemes:
        cand = second_runs[key]
        retained = base_sets[key] & second_sets[key]
        second_summary[key] = {"candidates": int(len(cand)),
                               "same_scheme_retained": int(len(retained))}
        print(f"[{key}] 二次筛选通过 {len(cand)} 只；同方案前后都通过 {len(retained)} 只")
        _print_scheme_table(cand, args.top)
    print(f"二次筛选后通过至少 1 个方案: {len(second_union)} 只；"
          f"4 方案交集: {len(second_inter)} 只"
          + (f" -> {sorted(second_inter)}" if second_inter else "（空）"))
    print(f"[{cur_date}] 全市场 4 方案交集: {len(cur_full_inter)} 只"
          + (f" -> {sorted(cur_full_inter)}" if cur_full_inter else "（空）"))

    # 方案间交叉计数（行=半年前方案，列=二次筛选方案）
    overlap = {bk: {ck: int(len(base_sets[bk] & second_sets[ck])) for ck in schemes}
               for bk in schemes}
    base_inter_df = _collect(base_feat, base_runs, codes=base_inter)
    second_inter_df = _collect(pool, second_runs, codes=second_inter)
    cur_full_inter_df = _collect(cur_feat, cur_full_runs, codes=cur_full_inter)

    # ---- 集合分析：多方案交集 / 跨时点交集 / 差集 ----
    ul_union = set().union(*cur_full_sets.values()) if cur_full_sets else set()
    both_dates_any = base_union & ul_union          # 两时点任意方案都通过
    same_scheme_both = set().union(*[
        base_sets[k] & cur_full_sets[k] for k in schemes
    ]) if schemes else set()                         # 两时点同一方案都通过
    cross_scheme_both = both_dates_any - same_scheme_both  # 差集：跨方案留存

    def _multi(sets: dict, min_n: int) -> set:
        union = set().union(*sets.values()) if sets else set()
        return {c for c in union if sum(c in sets[k] for k in schemes) >= min_n}

    multi_h = {n: _multi(base_sets, n) for n in (2, 3, 4)}
    multi_l = {n: _multi(cur_full_sets, n) for n in (2, 3, 4)}
    both_multi2 = multi_h[2] & multi_l[2]

    multi_h_df = _membership_table(multi_h[2], base_feat, cur_feat, base_sets, cur_full_sets, schemes)
    multi_l_df = _membership_table(multi_l[2], base_feat, cur_feat, base_sets, cur_full_sets, schemes)
    both_multi2_df = _membership_table(both_multi2, base_feat, cur_feat, base_sets, cur_full_sets, schemes)
    same_both_df = _membership_table(same_scheme_both, base_feat, cur_feat, base_sets, cur_full_sets, schemes)
    cross_both_df = _membership_table(cross_scheme_both, base_feat, cur_feat, base_sets, cur_full_sets, schemes)
    both_any_df = _membership_table(both_dates_any, base_feat, cur_feat, base_sets, cur_full_sets, schemes)

    print(f"\n--- 集合分析（{base_date} vs {cur_date}）---")
    print(f"两时点任意方案都通过（方案合集交集）: {len(both_dates_any)} 只")
    print(f"两时点同一方案都通过（相同方案交集）: {len(same_scheme_both)} 只")
    print(f"差集：方案合集交集 − 相同方案交集（跨方案留存）: {len(cross_scheme_both)} 只")
    _print_membership(cross_both_df, max(len(cross_both_df), 1))
    print(f"多方案：半年前 ≥2 {len(multi_h[2])} 只 / ≥3 {len(multi_h[3])} 只 / 4 方案 {len(multi_h[4])} 只；"
          f"上周 ≥2 {len(multi_l[2])} 只 / ≥3 {len(multi_l[3])} 只 / 4 方案 {len(multi_l[4])} 只")
    print(f"两时点都通过 ≥2 方案: {len(both_multi2)} 只")
    _print_membership(both_multi2_df, max(len(both_multi2_df), 1))

    def _membership_records(df: pd.DataFrame) -> list:
        if df.empty:
            return []
        cols = [c for c in MEMBERSHIP_COLUMNS[:10] if c in df.columns]
        return st._records(df[cols])

    def _top_records(run: pd.DataFrame) -> list:
        if run.empty:
            return []
        cols = [c for c in st.EXPORT_COLUMNS if c in run.columns]
        return st._records(run.head(args.top)[cols])

    def _detail_records(df: pd.DataFrame) -> list:
        if df.empty:
            return []
        cols = [c for c in UNION_EXPORT_BASE + [
            "in_A", "in_B", "in_C", "in_D", "score_A", "score_B", "score_C", "score_D",
        ] if c in df.columns]
        return st._records(df[cols])

    results = {
        "base_date": base_date,
        "date": cur_date,
        "base_universe_count": int(len(base_feat)),
        "current_universe_count": int(len(cur_feat)),
        "data_snapshot": {
            "base": _snapshot_info(base_date, args.lookback_days),
            "current": _snapshot_info(cur_date, args.lookback_days),
        },
        "base": {
            "scheme_counts": base_summary,
            "union_count": int(len(base_union)),
            "intersection_all4": sorted(base_inter),
            "top": {k: _top_records(base_runs[k]) for k in schemes},
        },
        "second_screening": {
            "pool_count": int(len(base_union)),
            "scheme_counts": {k: v["candidates"] for k, v in second_summary.items()},
            "same_scheme_retained": {k: v["same_scheme_retained"] for k, v in second_summary.items()},
            "union_count": int(len(second_union)),
            "intersection_all4": sorted(second_inter),
            "top": {k: _top_records(second_runs[k]) for k in schemes},
        },
        "current_full_intersection_all4": sorted(cur_full_inter),
        "intersection_details": {
            "base": _detail_records(base_inter_df),
            "rescreen": _detail_records(second_inter_df),
            "current_full": _detail_records(cur_full_inter_df),
        },
        "overlap_base_to_second": overlap,
        "set_analysis": {
            "definitions": {
                "both_dates_any_scheme": "半年前任意方案通过 且 上周任意方案通过（两时点方案并集的交集）",
                "same_scheme_both_dates": "半年前与上周通过同一个方案（各方案两时点交集再并）",
                "cross_scheme_both_dates": "both_dates_any_scheme - same_scheme_both_dates（跨方案留存）",
                "multi_scheme_H_ge2": "半年前同时通过 >=2 个方案",
                "multi_scheme_L_ge2": "上周同时通过 >=2 个方案",
                "multi_scheme_both_dates_ge2": "半年前与上周各自都通过 >=2 个方案",
            },
            "both_dates_any_scheme": {"count": int(len(both_dates_any)),
                                      "codes": sorted(both_dates_any)},
            "same_scheme_both_dates": {"count": int(len(same_scheme_both)),
                                       "codes": sorted(same_scheme_both)},
            "cross_scheme_both_dates": {"count": int(len(cross_scheme_both)),
                                        "codes": sorted(cross_scheme_both)},
            "same_minus_union": [],
            "halfyear_pool_dropped_count": int(len(base_union - ul_union)),
            "new_at_current_not_in_base_count": int(len(ul_union - base_union)),
            "multi_scheme": {
                "H_ge2": int(len(multi_h[2])), "H_ge3": int(len(multi_h[3])),
                "H_all4": int(len(multi_h[4])),
                "L_ge2": int(len(multi_l[2])), "L_ge3": int(len(multi_l[3])),
                "L_all4": int(len(multi_l[4])),
                "both_dates_ge2": {"count": int(len(both_multi2)),
                                   "codes": sorted(both_multi2)},
                "H_ge3_codes": sorted(multi_h[3]),
                "L_ge3_codes": sorted(multi_l[3]),
            },
            "cross_scheme_both_dates_details": _membership_records(cross_both_df),
            "multi_scheme_both_dates_details": _membership_records(both_multi2_df),
        },
        "notes": [
            "二次筛选池 = 半年前 4 方案候选的并集",
            "二次筛选 = 用较新基准日数据对上述池重跑同一套方案",
            "交集 = 同时通过 4 套方案（同一基准日）",
        ],
    }

    out_dir = Path(args.out_dir) if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        _export(base_union_df, out_dir / "base_union_candidates.csv")
        for key, cand in base_runs.items():
            _export(_collect(base_feat, {key: cand}), out_dir / f"base_{key}_candidates.csv")
        _export(base_inter_df, out_dir / "base_4way_intersection.csv")
        _export(second_union_df, out_dir / "rescreen_union_candidates.csv")
        for key, cand in second_runs.items():
            _export(_collect(pool, {key: cand}), out_dir / f"rescreen_{key}_candidates.csv")
        _export(second_inter_df, out_dir / "rescreen_4way_intersection.csv")
        _export(cur_full_inter_df, out_dir / "current_full_4way_intersection.csv")
        _export_membership(both_any_df, out_dir / "both_dates_any_scheme.csv")
        _export_membership(same_both_df, out_dir / "same_scheme_both_dates.csv")
        _export_membership(cross_both_df, out_dir / "cross_scheme_both_dates.csv")
        _export_membership(multi_h_df, out_dir / "multi_scheme_H_ge2.csv")
        _export_membership(multi_l_df, out_dir / "multi_scheme_L_ge2.csv")
        _export_membership(both_multi2_df, out_dir / "multi_scheme_both_dates_ge2.csv")
        results["files"] = sorted(p.name for p in out_dir.glob("*.csv")) + ["results.json"]
        (out_dir / "results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8")
        print(f"\n已保存结果 -> {out_dir}")


if __name__ == "__main__":
    main()
