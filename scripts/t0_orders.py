# -*- coding: utf-8 -*-
"""T0 盘前/盘中条件单生成器：把定稿规则翻译成「今天照抄就能挂的单子」，并限制每日笔数。

适用场景：不能整天盯盘、每天固定看一两次盘（或开盘前一次性挂条件单）的兼职操作。

用法（仓库根目录）:
  .venv/bin/python scripts/t0_orders.py                          # 盘前：按昨收算 13 只的关键位与三种预案
  .venv/bin/python scripts/t0_orders.py --now                    # 盘中/开盘后：拉实时缺口，直接给出「今天做什么」
  .venv/bin/python scripts/t0_orders.py --now --max-orders 1     # 只留今天最该做的那 1 笔
  .venv/bin/python scripts/t0_orders.py --codes 603799,601168 --now
  .venv/bin/python scripts/t0_orders.py --json

规则口径与 experiments/2026-12-21_t0-playbook-v2-winrate/ 一致：
  缺口 >= +0.5%：10:00 收盘跌破开盘价才反T（卖出价=10:00 收盘），回补 支撑+0.02，止损 卖出价 x1.01；
                10:00 仍在开盘价上方 -> 不反T，改挂区间正T（买 支撑-0.03 / 卖 阻力-0.03）
  缺口 <= -0.5%：09:35~10:00 若 5 分钟收盘收回开盘价 -> 按开盘价买入，目标 昨收+0.6ATR，止损 前 30 分钟低点-0.05
  平开        ：区间正T，买 支撑-0.03 / 卖 阻力-0.03，止损 入场-0.35ATR；目标空间 <0.5ATR 当日不做
  每日每票最多 1 笔，15:00 前平仓；T0 需要底仓（反T 先卖后买）。
"""
from __future__ import annotations

import argparse
import json

import pandas as pd

import _common as common
import market_context as mc
import tech_levels

WATCHLIST = common.ROOT / "state" / "t0_focus_watchlist.csv"
ROUND_STEP = 0.5      # 整数关口步长（元）
TICK = 0.01
MIN_SPACE_ATR = 0.5   # 区间正T 目标空间门槛（ATR 倍数）
# 单票例外（依据 experiments/2026-12-21_000969-diagnosis-and-market-filter/）：
# 000969 低开日 C 胜率仅 33%，只做高开反T；平开/低开当日不参与。
EXCEPTIONS = {"000969": {"only_gap_up": True}}
TARGET_ATR = 0.6      # 低开修复目标
STOP_ATR = 0.35       # 区间正T 止损
GAP = 0.5             # 缺口阈值（%）


def load_watchlist(codes: str = "") -> pd.DataFrame:
    wl = pd.read_csv(WATCHLIST, encoding="utf-8-sig")
    wl["code"] = wl["code"].astype(str).str.zfill(6)
    if codes:
        want = [c.strip().zfill(6) for c in codes.split(",") if c.strip()]
        wl = wl[wl["code"].isin(want)].copy()
        wl["_o"] = wl["code"].map({c: i for i, c in enumerate(want)})
        wl = wl.sort_values("_o").drop(columns="_o")
    return wl.reset_index(drop=True)


def levels(code: str, end: str, exclude: str | None = None) -> dict:
    """盘前关键位（与 t0_intraday_review 同口径：支撑 = max{昨低, S1, 23.6%回撤, 下方整数关口}）。"""
    sym = common.normalize_symbol(code)
    path = common.find_covering_cache("a", sym, "daily", "qfq", end, end)
    if path is None:
        raise RuntimeError(f"{code} 缺少日线缓存（先跑 scripts/fetch.py daily {code}）")
    d = pd.read_csv(path)
    d["date"] = d["date"].astype(str).str[:10]
    d = d[d["date"] <= end].sort_values("date")
    if exclude:                       # --now 时剔除「当天」：当天日线可能已含收盘，会和实时缺口错配
        d = d[d["date"] < exclude]
    if len(d) < 2:
        raise RuntimeError(f"{code} 日线不足 2 根")
    prev_date = str(d["date"].iloc[-1])
    snap = tech_levels.snapshot(code, prev_date, refresh=False)
    prev_close, atr, pivot = snap["close"], snap["atr14"], snap["pivot"]
    fib = ((snap.get("fib_20d") or {}).get("levels") or {}).get("23.6%")
    rnd_down = int(prev_close / ROUND_STEP) * ROUND_STEP
    rnd_up = (int(prev_close / ROUND_STEP) + 1) * ROUND_STEP
    sup_pool = [v for v in (snap["low"], pivot["S1"], fib, rnd_down) if v]
    res_pool = [v for v in (snap["high"], pivot["R1"], rnd_up, rnd_up + ROUND_STEP) if v]
    below = [v for v in sup_pool if v <= prev_close * 1.0005]
    above = [v for v in res_pool if v >= prev_close * 0.9995]
    sup_px = max(below) if below else min(sup_pool)
    res_px = min(above) if above else max(res_pool)
    buy_px = round(sup_px - 0.03, 2)
    sell_px = round(res_px - 0.03, 2)
    return {
        "code": code, "prev_date": prev_date, "prev_close": round(float(prev_close), 2),
        "atr": round(float(atr), 2), "atr_pct": round(float(atr) / float(prev_close) * 100, 2),
        "sup": round(float(sup_px), 2), "res": round(float(res_px), 2),
        "buy": buy_px, "sell": sell_px,
        "stop_a": round(buy_px - STOP_ATR * float(atr), 2),
        "space_atr": round((sell_px - buy_px) / float(atr), 2),
        "gap_up_px": round(float(prev_close) * (1 + GAP / 100), 2),
        "gap_dn_px": round(float(prev_close) * (1 - GAP / 100), 2),
        "cover_px": round(float(sup_px) + 0.02, 2),
        "target_c": round(float(prev_close) + TARGET_ATR * float(atr), 2),
    }


def plan_text(row: dict) -> tuple[str, str, str]:
    """返回 (情景/动作, 可执行方式, 需要盯盘的时间点)。"""
    if row.get("now"):
        gap = row["gap_pct"]
        if gap is not None and gap >= GAP:
            if row.get("c1000_ok") is None:
                act = f"高开 {gap:+.2f}%：**09:35 不动作**，10:00 看是否跌破开盘价 {row['now_open']:.2f}"
                how, when = "两段式：10:00 手动确认后挂卖单", "10:00"
            elif row["c1000_ok"]:
                act = f"高开 {gap:+.2f}% 且 10:00 仍在开盘价上方 → **不反T**，挂 买 {row['buy']:.2f} / 卖 {row['sell']:.2f}"
                how, when = "限价单（可预挂）", "10:00 确认后"
            else:
                act = f"高开 {gap:+.2f}% 且 10:00 已跌破开盘价 → **反T 卖出**，回补 {row['cover_px']:.2f}，止损 +1%"
                how, when = "手动市价/限价卖（需底仓）", "10:00"
            return act, how, when
        if gap is not None and gap <= -GAP:
            act = f"低开 {gap:+.2f}%：09:35~10:00 若 5 分钟收盘收回开盘价 {row['now_open']:.2f} → 买入，目标 {row['target_c']:.2f}"
            how = "盯盘 30 分钟（无法预挂）"
            return act, how, "09:35~10:00"
        act = (f"平开 {gap:+.2f}%：挂 买 {row['buy']:.2f} / 卖 {row['sell']:.2f}"
               + ("" if row["space_atr"] >= MIN_SPACE_ATR else f" → **空间仅 {row['space_atr']}ATR，当日不做**"))
        return act, "限价单（可预挂）", "09:30 前挂好"
    pre = (f"① 高开≥{row['gap_up_px']:.2f}：10:00 跌破开盘价 → 反T，回补 {row['cover_px']:.2f}；未跌破 → 挂 买 {row['buy']:.2f}/卖 {row['sell']:.2f}　"
           f"② 低开≤{row['gap_dn_px']:.2f}：收回开盘价 → 买，目标 {row['target_c']:.2f}　"
           f"③ 平开：挂 买 {row['buy']:.2f} / 卖 {row['sell']:.2f}"
           + ("" if row["space_atr"] >= MIN_SPACE_ATR else "（空间不足，平开不做）"))
    return pre, "条件单 / 两段式", "09:30 前挂好"


def build(end: str | None = None, codes: str = "", now: bool = False,
          max_orders: int = 2, refresh: bool = False) -> dict:
    end = common.norm_date(end) if end else common.today()
    wl = load_watchlist(codes)
    syms = [common.normalize_symbol(c) for c in wl["code"]]
    rt = mc.realtime(syms) if now else {}
    rows, errs = [], []
    for _, w in wl.iterrows():
        code, name = w["code"], w["name"]
        try:
            r = levels(code, end, exclude=common.today() if now else None)
        except Exception as exc:
            errs.append({"code": code, "name": name, "error": f"{type(exc).__name__}: {exc}"})
            continue
        r["name"] = name
        r["priority"] = int(w.get("rank", 0) or 0) or len(rows) + 1
        if now:
            q = rt.get(common.normalize_symbol(code)) or {}
            if q:
                r["now"] = True
                r["now_open"] = q["open"]
                r["now_price"] = q["price"]
                r["gap_pct"] = q["gap_pct"]
                r["c1000_ok"] = None
            else:
                r["gap_pct"] = None
        r["act"], r["how"], r["when"] = plan_text(r)
        rows.append(r)
    # 今日可做性排序：缺口档位质量（低开修复 > 高开反T > 平开区间）> 优先级
    def score(r: dict) -> tuple:
        """(可做性等级, 优先级)：3=低开修复 2=高开反T 1=平开区间 0=不做。"""
        exc = EXCEPTIONS.get(r["code"], {})
        gap = r.get("gap_pct")
        if exc.get("only_gap_up") and (gap is None or gap < GAP):
            return (0, r["priority"])          # 例外票：只在明确高开时参与
        if gap is None:                        # 盘前：只看空间
            return (1 if r["space_atr"] >= MIN_SPACE_ATR else 0, r["priority"])
        if gap <= -GAP:
            return (3, r["priority"])
        if gap >= GAP:
            return (2, r["priority"])
        return (1 if r["space_atr"] >= MIN_SPACE_ATR else 0, r["priority"])

    rows.sort(key=lambda r: (r["priority"] if not now else -score(r)[0], score(r)[1]))
    cand = [r for r in rows if score(r)[0] > 0]
    todo = sorted(cand, key=lambda r: (-score(r)[0], score(r)[1]))[:max_orders]
    return {"end": end, "now": now, "max_orders": max_orders,
            "todo": [{k: r[k] for k in ("code", "name", "priority", "gap_pct", "act", "how", "when")
                      if k in r} for r in todo],
            "rows": rows, "errors": errs,
            "context": mc.build(end, ["宽基"], with_pool=True, now=now, refresh=refresh)}


def print_text(res: dict) -> None:
    print(f"T0 条件单  基准日 {res['end']}" + ("（含实时缺口）" if res["now"] else "（盘前预案）")
          + f"  每日上限 {res['max_orders']} 笔")
    hdr = (f"  {'#':>2s} {'股票':10s} {'昨收':>7s} {'ATR':>6s} {'支撑':>7s} {'阻力':>7s} "
           f"{'买':>7s} {'卖':>7s} {'空间':>5s} {'反T回补':>7s} {'修复目标':>7s}")
    print(hdr)
    for r in res["rows"]:
        print(f"  {r['priority']:2d} {r['code']+' '+r['name'][:4]:10s} {r['prev_close']:7.2f} {r['atr']:6.2f} "
              f"{r['sup']:7.2f} {r['res']:7.2f} {r['buy']:7.2f} {r['sell']:7.2f} {r['space_atr']:5.1f} "
              f"{r['cover_px']:7.2f} {r['target_c']:7.2f}")
    if res["now"]:
        print("\n[今日动作]")
        for r in res["rows"]:
            if "gap_pct" not in r:
                print(f"  {r['code']} {r['name']}：无实时数据")
                continue
            print(f"  {r['code']} {r['name']}（{r['how']} / {r['when']}）")
            print(f"      {r['act']}")
    print(f"\n[今天最多做 {res['max_orders']} 笔，建议顺序]")
    for i, r in enumerate(res["todo"], 1):
        print(f"  {i}. {r['code']} {r['name']}  [{r['when']}] {r['act']}")
    if not res["todo"]:
        print("  今天没有符合门槛的机会 → 空仓等明天（这本身就是策略的一部分）")
    ctx = res["context"]
    if ctx["alerts"]:
        print("\n[市场纪律]")
        for a in ctx["alerts"]:
            print("  - " + a)
    if res["errors"]:
        print("\n[缺数据]")
        for e in res["errors"]:
            print(f"  {e['code']} {e['name']}: {e['error']}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="T0 盘前/盘中条件单生成器")
    ap.add_argument("--end", help="基准日 YYYY-MM-DD，默认今天")
    ap.add_argument("--codes", default="", help="只算指定代码，逗号分隔")
    ap.add_argument("--now", action="store_true", help="拉实时快照，按今日缺口给动作")
    ap.add_argument("--max-orders", type=int, default=2, help="每日最多几笔（默认 2）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    res = build(a.end, a.codes, a.now, a.max_orders, a.refresh)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print_text(res)


if __name__ == "__main__":
    main()
