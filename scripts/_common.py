# -*- coding: utf-8 -*-
"""scripts/ 公共工具：符号规范化、data/ 缓存读写与输出格式化。"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


def init_console() -> None:
    """Windows 下保证中文输出不因默认编码报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def normalize_symbol(code: str) -> str:
    """600519 -> sh600519；000001 -> sz000001；已带 sh/sz/bj 前缀的原样返回。"""
    code = code.strip().lower()
    if code.startswith(("sh", "sz", "bj")):
        return code
    if not (code.isdigit() and len(code) == 6):
        raise ValueError(f"无法识别的 A 股代码: {code!r}")
    if code.startswith(("6", "9", "5")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def norm_date(value: str) -> str:
    """把 YYYY-MM-DD 或 YYYYMMDD 统一成 YYYY-MM-DD。"""
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"日期格式应为 YYYY-MM-DD 或 YYYYMMDD: {value!r}")


def today() -> str:
    return dt.date.today().isoformat()


def cache_file(market: str, symbol: str, freq: str, adjust: str, start: str, end: str) -> Path:
    return DATA_DIR / f"{market}_{symbol}_{freq}_{adjust}_{start}_{end}.csv"


def _norm_date_col(df: pd.DataFrame) -> pd.DataFrame:
    if "date" in df.columns:
        df = df.copy()
        df["date"] = df["date"].astype(str).str[:10]
    return df


def find_covering_cache(market: str, symbol: str, freq: str, adjust: str, start: str, end: str) -> Path | None:
    """找一个覆盖 [start, end] 的缓存文件（同键前缀、区间覆盖）。"""
    prefix = f"{market}_{symbol}_{freq}_{adjust}"
    pattern = re.compile(
        rf"^{re.escape(prefix)}_(\d{{4}}-\d{{2}}-\d{{2}})_(\d{{4}}-\d{{2}}-\d{{2}})\.csv$"
    )
    if not DATA_DIR.exists():
        return None
    best = None
    for path in DATA_DIR.glob(f"{prefix}_*.csv"):
        m = pattern.match(path.name)
        if not m:
            continue
        c_start, c_end = m.group(1), m.group(2)
        if c_start <= start and c_end >= end and (best is None or c_start > best[0]):
            best = (c_start, path)
    return best[1] if best else None


def save_cache(df: pd.DataFrame, path: Path, meta: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    df = _norm_date_col(df)
    df.to_csv(path, index=False, encoding="utf-8")
    payload = dict(meta)
    payload.update({
        "rows": int(len(df)),
        "columns": list(df.columns),
        "fetched_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    path.with_suffix(".meta.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )


def load_cached_or_fetch(market: str, symbol: str, freq: str, adjust: str, start: str, end: str,
                         fetch, source: str, refresh: bool = False):
    """缓存优先返回 (df, origin)：命中覆盖区间就切片返回，否则 fetch() 并落盘。"""
    if not refresh:
        path = find_covering_cache(market, symbol, freq, adjust, start, end)
        if path is not None:
            df = pd.read_csv(path)
            if "date" in df.columns:
                df["date"] = df["date"].astype(str).str[:10]
                df = df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)
            return df, f"缓存 {path.name}"
    df = _norm_date_col(fetch()).reset_index(drop=True)
    path = cache_file(market, symbol, freq, adjust, start, end)
    save_cache(df, path, {
        "source": source, "market": market, "symbol": symbol,
        "freq": freq, "adjust": adjust, "start": start, "end": end,
    })
    return df, f"联网 {source}"


def _records(df: pd.DataFrame):
    df = df.copy()
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            df[col] = df[col].dt.strftime("%Y-%m-%d %H:%M:%S")
        elif df[col].dtype == object:
            df[col] = df[col].map(
                lambda v: v.strftime("%Y-%m-%d") if isinstance(v, dt.date) and not isinstance(v, dt.datetime)
                else v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, dt.datetime) else v
            )
    return json.loads(df.to_json(orient="records", force_ascii=False))


def emit_dataframe(df: pd.DataFrame, as_json: bool = False, show_all: bool = False,
                   header: str | None = None, note: str | None = None) -> None:
    """文本模式默认只显示最后 10 行（--all 显示全部）；JSON 输出全部记录。"""
    if note:
        print(note, file=sys.stderr if as_json else sys.stdout)
    if as_json:
        print(json.dumps(_records(df), ensure_ascii=False, indent=2))
        return
    if header:
        print(header)
    n = len(df)
    if n == 0:
        print("(无数据)")
        return
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 240)
    pd.set_option("display.max_colwidth", 80)
    if not show_all and n > 10:
        print(f"共 {n} 行，显示最后 10 行（--all 显示全部）")
        print(df.tail(10).to_string(index=False))
    else:
        print(f"共 {n} 行")
        print(df.to_string(index=False))
