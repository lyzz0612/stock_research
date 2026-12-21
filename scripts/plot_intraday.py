# -*- coding: utf-8 -*-
"""A 股分时图（1 分钟线）+ T0 买卖点标记（仅使用项目 .venv）。

数据默认来自腾讯 mkline（m1，单次最多约 320 根，约 1.3 个交易日），
也可以用 --csv 读取已保存的分钟线（列：time, open, high, low, close, volume；
time 为 YYYYMMDDHHMM，或带日期时间的字符串）。

用法（从仓库根目录运行）:
  .venv\\Scripts\\python.exe scripts\\plot_intraday.py --code 603799 --date 2026-12-21
  .venv\\Scripts\\python.exe scripts\\plot_intraday.py --code 603799 --date 2026-12-21 \\
      --marks marks.json --out experiments\\...\\figures\\603799_2026-12-21.png
  .venv\\Scripts\\python.exe scripts\\plot_intraday.py --csv m1.csv --code 603799 \\
      --date 2026-12-21 --prev-close 33.50 --out out.png

marks JSON（可选，结构示例）:
{
  "marks": [
    {"time": "1044", "price": 33.37, "side": "buy", "primary": true,
     "label": "买点 B 10:44 @33.37", "note": "日内低点"}
  ],
  "bands": [{"start": "1044", "end": "1341", "label": "正T 持有窗口"}],
  "levels": [{"price": 33.83, "label": "早盘高点 33.83"}],
  "volume_notes": [{"time": "1332", "text": "13:32 放量 7113 手"}],
  "notes": "主方案：...",
  "footnote": "数据来源 / 免责声明..."
}

口径:
- 分时价用每分钟收盘价；09:30 为集合竞价 bar，其余为 09:31–11:30、13:01–15:00。
- 均价线 VWAP = 累计成交额 / 累计成交量，每根 bar 用 (H+L+C)/3 近似成交均价。
- 昨收默认取同一份分钟数据中前一交易日最后一根的收盘价，也可用 --prev-close 指定。
- 图上标注的价格默认用 marks 里的 price（未指定时：买点用当根最低价、卖点用当根最高价）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import _common as common
from plot_utils import COLORS, save_figure, setup_matplotlib, style_axes

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}

REQUIRED_COLUMNS = ["time", "open", "high", "low", "close", "volume"]


def fetch_m1(sym: str, count: int = 320):
    """拉取腾讯 m1 K 线，返回 (DataFrame, 股票名称)。"""
    r = requests.get("https://ifzq.gtimg.cn/appstock/app/kline/mkline",
                     params={"param": f"{sym},m1,,{count}"}, headers=UA, timeout=15)
    r.raise_for_status()
    data = r.json()["data"][sym]
    name = data["qt"][sym][1]
    rows = data.get("m1") or []
    df = pd.DataFrame(
        [{"time": str(b[0]), "open": float(b[1]), "high": float(b[3]), "low": float(b[4]),
          "close": float(b[2]), "volume": float(b[5])} for b in rows],
        columns=REQUIRED_COLUMNS,
    )
    return df, name


def load_csv(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"time": str})
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"{path} 缺少列: {missing}；需要 {REQUIRED_COLUMNS}")
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c])
    return df


def split_times(df: pd.DataFrame) -> pd.DataFrame:
    """把 time 拆成 date(YYYYMMDD) 与 hm(HHMM)。支持 YYYYMMDDHHMM / 日期时间字符串。"""
    df = df.copy()
    t = df["time"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    is_compact = t.str.replace(r"\D", "", regex=True).str.len().ge(12)
    if is_compact.all():
        df["date"] = t.str[:8]
        df["hm"] = t.str[8:12]
    else:
        parsed = pd.to_datetime(t, format="mixed")
        df["date"] = parsed.dt.strftime("%Y%m%d")
        df["hm"] = parsed.dt.strftime("%H%M")
    return df


def norm_hm(value: str) -> str:
    """10:44 / 1044 -> 1044。"""
    s = str(value).strip().replace(":", "")
    if not (s.isdigit() and len(s) == 4):
        raise ValueError(f"时间应为 HHMM 或 HH:MM: {value!r}")
    return s


def fmt_hm(hm: str) -> str:
    return f"{hm[:2]}:{hm[2:]}"


def load_marks(path: str | Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return {"marks": payload}
    if not isinstance(payload, dict):
        raise ValueError("marks 文件应为对象或数组")
    return payload


def _build_marks(ax, hm_to_idx: dict, today: pd.DataFrame, cfg: dict) -> list[dict]:
    drawn = []
    for m in cfg.get("marks", []):
        hm = norm_hm(m["time"])
        if hm not in hm_to_idx:
            raise ValueError(f"标注时间 {hm} 不在分时数据中")
        idx = hm_to_idx[hm]
        side = str(m.get("side", "sell")).lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"side 应为 buy/sell: {m}")
        if "price" in m and m["price"] is not None:
            price = float(m["price"])
        else:
            price = float(today.loc[idx, "low" if side == "buy" else "high"])
        primary = bool(m.get("primary", True))
        color = COLORS["buy"] if side == "buy" else COLORS["sell"]
        marker = "^" if side == "buy" else "v"
        ax.scatter([idx], [price], marker=marker, s=150 if primary else 85,
                   color=color, edgecolors="white", linewidths=1.2, zorder=7)

        text = str(m.get("label", ""))
        if m.get("note"):
            text = f"{text}\n{m['note']}" if text else str(m["note"])
        default_offset = [0, -36 if primary else -26] if side == "buy" else [0, 36 if primary else 26]
        offset = m.get("offset", default_offset)
        ax.annotate(
            text, xy=(idx, price), xytext=offset, textcoords="offset points",
            ha=m.get("ha", "center"), va="top" if side == "buy" else "bottom",
            fontsize=9.6 if primary else 8.6, color=color,
            fontweight="bold" if primary else "normal",
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec=color, alpha=0.92, lw=0.8),
            arrowprops=dict(arrowstyle="-|>", color=color, lw=1.1, shrinkA=2, shrinkB=4),
            zorder=8,
        )
        drawn.append({"time": fmt_hm(hm), "side": side, "price": price,
                      "label": m.get("label", ""), "primary": primary})
    return drawn


def plot_intraday(df: pd.DataFrame, target: str, prev_close: float | None = None,
                  marks_cfg: dict | None = None, name: str = "", code: str = "",
                  title: str | None = None, out: str | Path | None = None,
                  dpi: int = 160) -> dict:
    """画分时图并保存，返回统计字典。"""
    target = target.replace("-", "")
    df = split_times(df).sort_values(["date", "hm"]).reset_index(drop=True)
    today = df[df["date"] == target].reset_index(drop=True)
    if today.empty:
        raise ValueError(f"没有 {target} 的分时数据（数据日期: {sorted(df['date'].unique())}）")
    if prev_close is None:
        prev = df[df["date"] < target]
        if prev.empty:
            raise ValueError("数据中没有前一交易日，无法确定昨收；请用 --prev-close 指定")
        prev_close = float(prev["close"].iloc[-1])
    prev_close = float(prev_close)

    cfg = marks_cfg or {}
    x = np.arange(len(today))
    close = today["close"].to_numpy(dtype=float)
    high = today["high"].to_numpy(dtype=float)
    low = today["low"].to_numpy(dtype=float)
    open_ = today["open"].to_numpy(dtype=float)
    volume = today["volume"].to_numpy(dtype=float)
    hm_to_idx = {hm: i for i, hm in enumerate(today["hm"])}

    typical = (high + low + close) / 3.0
    amount = volume * 100.0 * typical
    cum_vol = np.cumsum(volume)
    vwap = np.divide(np.cumsum(amount), cum_vol * 100.0,
                     out=np.full_like(close, np.nan), where=cum_vol > 0)
    vwap = pd.Series(vwap).ffill().to_numpy()

    open_px = float(open_[0])
    close_px = float(close[-1])
    high_px = float(high.max())
    low_px = float(low.min())
    high_idx = int(np.argmax(high))
    low_idx = int(np.argmin(low))
    high_hm = str(today.loc[high_idx, "hm"])
    low_hm = str(today.loc[low_idx, "hm"])
    total_volume = float(volume.sum())
    total_amount = float(amount.sum())
    pct_chg = (close_px / prev_close - 1.0) * 100.0
    amplitude = (high_px - low_px) / prev_close * 100.0
    vwap_last = float(vwap[-1])

    plt = setup_matplotlib()
    import matplotlib.ticker as mticker

    fig = plt.figure(figsize=(14, 8.4))
    gs = fig.add_gridspec(2, 1, height_ratios=[3.2, 1], hspace=0.08,
                          top=0.90, bottom=0.09, left=0.075, right=0.92)
    ax = fig.add_subplot(gs[0])
    axv = fig.add_subplot(gs[1], sharex=ax)

    # ---- 价格面板 ----
    ax.plot(x, close, color=COLORS["price"], lw=1.6, label="分时价", zorder=3)
    ax.plot(x, vwap, color=COLORS["vwap"], lw=1.3, label="均价线 VWAP", zorder=2)
    ax.axhline(prev_close, color=COLORS["prev_close"], lw=0.9, ls="--",
               label=f"昨收 {prev_close:.2f}", zorder=1)

    level_prices = []
    for lvl in cfg.get("levels", []):
        p = float(lvl["price"])
        level_prices.append(p)
        ax.axhline(p, color=lvl.get("color", "#9a9a9a"),
                   lw=float(lvl.get("linewidth", 0.9)),
                   ls=lvl.get("linestyle", ":"), alpha=0.75, zorder=1)
        if lvl.get("label"):
            ax.text(float(lvl.get("label_x", 0.4)), p, f" {lvl['label']}", fontsize=8.4,
                    color=lvl.get("color", "#8a8a8a"), va="bottom", ha="left", zorder=4)

    mark_prices = [float(m["price"]) for m in cfg.get("marks", []) if m.get("price") is not None]
    lo = min([low_px, prev_close, *vwap, *mark_prices, *level_prices])
    hi = max([high_px, prev_close, *vwap, *mark_prices, *level_prices])
    pad = max((hi - lo) * 0.20, 0.02)
    ax.set_ylim(lo - pad, hi + pad)
    ax.set_xlim(-0.5, len(today) - 0.5)
    ax.set_ylabel("价格（元）")
    style_axes(ax, grid_axis="both", grid_alpha=0.55)

    sec = ax.secondary_yaxis(
        "right",
        functions=(lambda p: (p / prev_close - 1.0) * 100.0,
                   lambda q: prev_close * (1.0 + q / 100.0)),
    )
    sec.set_ylabel("涨跌幅")
    sec.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:+.2f}%"))
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:.2f}"))

    # 持有窗口底色与标签
    y_top = hi + pad
    for band in cfg.get("bands", []):
        i0 = hm_to_idx[norm_hm(band["start"])]
        i1 = hm_to_idx[norm_hm(band["end"])]
        if i1 < i0:
            i0, i1 = i1, i0
        ax.axvspan(i0, i1, color=band.get("color", COLORS["band"]), alpha=0.07, lw=0, zorder=0)
        if band.get("label"):
            ax.text((i0 + i1) / 2.0, y_top - pad * 0.25, str(band["label"]),
                    ha="center", va="top", fontsize=9.2, color="#8a6d00",
                    bbox=dict(boxstyle="round,pad=0.28", fc="white", ec="#e6c35c",
                              alpha=0.9, lw=0.8), zorder=5)

    drawn_marks = _build_marks(ax, hm_to_idx, today, cfg)

    # 图例放左上
    ax.legend(loc="upper left", fontsize=8.6, frameon=True, framealpha=0.9,
              edgecolor="#cccccc", ncol=3, borderpad=0.4)

    stats_line = (
        f"昨收 {prev_close:.2f}   开 {open_px:.2f}   高 {high_px:.2f}（{fmt_hm(high_hm)}）   "
        f"低 {low_px:.2f}（{fmt_hm(low_hm)}）   收 {close_px:.2f}（{pct_chg:+.2f}%）   "
        f"均价 {vwap_last:.2f}   成交额 {total_amount / 1e8:.2f} 亿"
    )
    ax.set_title(stats_line, loc="left", fontsize=9.6, color="#555555", pad=8)
    ax.tick_params(axis="x", labelbottom=False)

    # ---- 成交量面板 ----
    vol_colors = [COLORS["up"] if c > o else COLORS["down"] if c < o else COLORS["flat"]
                  for o, c in zip(open_, close)]
    axv.bar(x, volume, width=0.82, color=vol_colors, alpha=0.85, zorder=2)
    axv.set_ylabel("成交量（手）")
    axv.set_ylim(0, max(float(volume.max()) * 1.18, 1.0))
    style_axes(axv, grid_axis="y", grid_alpha=0.55)
    axv.yaxis.set_major_formatter(
        mticker.FuncFormatter(lambda v, _: f"{v / 10000:.1f}万" if v >= 10000 else f"{v:.0f}"))
    for vn in cfg.get("volume_notes", []):
        hm = norm_hm(vn["time"])
        if hm not in hm_to_idx:
            continue
        idx = hm_to_idx[hm]
        axv.annotate(str(vn.get("text", "")), xy=(idx, volume[idx]), xytext=vn.get("offset", [0, 8]),
                     textcoords="offset points", ha="center", va="bottom", fontsize=8.4,
                     color=COLORS["text"],
                     bbox=dict(boxstyle="round,pad=0.22", fc="white", ec="#cccccc", alpha=0.9, lw=0.6),
                     arrowprops=dict(arrowstyle="-|>", color="#888888", lw=0.8,
                                     shrinkA=2, shrinkB=2),
                     zorder=5)

    tick_specs = [("0930", "09:30"), ("1030", "10:30"), ("1130", "11:30/13:00"),
                  ("1400", "14:00"), ("1500", "15:00")]
    tick_pos = [hm_to_idx[hm] for hm, _ in tick_specs if hm in hm_to_idx]
    tick_lab = [lab for hm, lab in tick_specs if hm in hm_to_idx]
    axv.set_xticks(tick_pos)
    axv.set_xticklabels(tick_lab, fontsize=9.2)

    main_title = title or f"{name or code} {code} · {target[:4]}-{target[4:6]}-{target[6:]} 分时图（T0 时机）"
    fig.suptitle(main_title, fontsize=15, fontweight="bold", y=0.975)

    notes = []
    if cfg.get("notes"):
        notes.append(str(cfg["notes"]))
    default_foot = ("数据来源：腾讯 mkline m1（分钟标签为结束时刻）；未计交易费用与滑点；"
                    "仅作复盘记录，不构成投资建议。")
    notes.append(str(cfg.get("footnote") or default_foot))
    fig.text(0.075, 0.012, "\n".join(notes), fontsize=8.2, color="#666666",
             ha="left", va="bottom")

    if out is None:
        out = Path(__file__).resolve().parent / "tmp" / f"{code}_{target}_intraday.png"
    out_path = save_figure(fig, out, dpi=dpi)
    plt.close(fig)

    return {
        "code": code, "name": name, "date": f"{target[:4]}-{target[4:6]}-{target[6:]}",
        "prev_close": prev_close, "open": open_px, "high": high_px, "low": low_px,
        "close": close_px, "high_time": fmt_hm(high_hm), "low_time": fmt_hm(low_hm),
        "pct_chg": round(pct_chg, 4), "amplitude_pct": round(amplitude, 4),
        "vwap": round(vwap_last, 4), "volume_lots": total_volume,
        "amount_yuan": round(total_amount, 2), "marks": drawn_marks, "out": str(out_path),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="A 股分时图 + T0 买卖点标记（使用项目 .venv）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--code", required=True, help="A 股代码，如 603799")
    parser.add_argument("--name", default="", help="股票名称（仅用于标题；联网取数时自动获取）")
    parser.add_argument("--date", default="", help="交易日 YYYY-MM-DD，默认今天")
    parser.add_argument("--csv", help="从 CSV 读分钟线（不联网）；列见脚本说明")
    parser.add_argument("--prev-close", type=float, help="昨收；省略时从分钟数据的前一交易日取")
    parser.add_argument("--marks", help="买卖点标注 JSON 文件，格式见脚本说明")
    parser.add_argument("--title", help="图标题")
    parser.add_argument("--out", help="输出 PNG 路径；默认 scripts/tmp/<code>_<date>_intraday.png")
    parser.add_argument("--count", type=int, default=320, help="腾讯 m1 拉取根数，默认 320")
    parser.add_argument("--dpi", type=int, default=160, help="输出分辨率，默认 160")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出统计结果")
    return parser


def main(argv=None) -> None:
    common.init_console()
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        code = args.code.strip()
        if args.csv:
            df = load_csv(args.csv)
            name = args.name or code
        else:
            sym = common.normalize_symbol(code)
            df, fetched_name = fetch_m1(sym, args.count)
            name = args.name or fetched_name
        date = common.norm_date(args.date) if args.date else common.today()
        marks_cfg = load_marks(args.marks) if args.marks else {}
        stats = plot_intraday(df, date, prev_close=args.prev_close, marks_cfg=marks_cfg,
                              name=name, code=code, title=args.title, out=args.out, dpi=args.dpi)
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return
    print(f"[{stats['name']} {stats['code']}] {stats['date']} 分时图")
    print(f"昨收 {stats['prev_close']:.2f}  开 {stats['open']:.2f}  高 {stats['high']:.2f}"
          f"（{stats['high_time']}）  低 {stats['low']:.2f}（{stats['low_time']}）"
          f"  收 {stats['close']:.2f}（{stats['pct_chg']:+.2f}%）")
    print(f"振幅 {stats['amplitude_pct']:.2f}%  均价 {stats['vwap']:.2f}  "
          f"成交量 {stats['volume_lots']:.0f} 手  成交额 {stats['amount_yuan'] / 1e8:.2f} 亿")
    for m in stats["marks"]:
        print(f"  {m['time']} {m['side']} @{m['price']:.2f}  {m['label']}")
    print(f"图片已保存: {stats['out']}")


if __name__ == "__main__":
    main()
