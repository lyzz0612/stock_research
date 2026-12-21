# -*- coding: utf-8 -*-
"""画图公共工具（仅使用项目 .venv，依赖 matplotlib）。

提供：
- setup_matplotlib()：Agg 后端 + 中文字体 + A 股红涨绿跌配色，返回 pyplot
- save_figure()：保存图片并自动创建目录
- style_axes()：统一坐标轴风格（去上/右边框、虚线网格）
- annotate_point()：带箭头的文字标注

后续分时图 / K 线图 / 回测曲线等脚本都可复用本模块。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib as mpl

ROOT = Path(__file__).resolve().parents[1]

# A 股配色约定：红涨绿跌
COLORS = {
    "up": "#d64541",
    "down": "#2e9e5b",
    "flat": "#7f8c8d",
    "price": "#1f4e99",
    "vwap": "#e29a00",
    "prev_close": "#8a8a8a",
    "grid": "#dcdcdc",
    "buy": "#d32f2f",
    "sell": "#1e8e3e",
    "band": "#f2b705",
    "text": "#333333",
    "muted": "#777777",
    "bg": "#ffffff",
}

_FONT_CANDIDATES = [
    "Microsoft YaHei",
    "Noto Sans SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "SimHei",
    "DengXian",
    "Noto Sans CJK JP",
    "DejaVu Sans",
]


def setup_matplotlib():
    """配置 matplotlib：Agg 后端（无界面保存图片）、中文字体、A 股配色。返回 pyplot。"""
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    available = {f.name for f in font_manager.fontManager.ttflist}
    fonts = [name for name in _FONT_CANDIDATES if name in available] or ["DejaVu Sans"]
    plt.rcParams.update({
        "font.sans-serif": fonts,
        "font.family": "sans-serif",
        "axes.unicode_minus": False,
        "figure.facecolor": COLORS["bg"],
        "axes.facecolor": COLORS["bg"],
        "savefig.facecolor": COLORS["bg"],
        "axes.edgecolor": "#555555",
        "axes.labelcolor": COLORS["text"],
        "text.color": COLORS["text"],
        "xtick.color": "#444444",
        "ytick.color": "#444444",
        "grid.color": COLORS["grid"],
        "grid.linewidth": 0.6,
    })
    return plt


def save_figure(fig, path, dpi: int = 160, tight: bool = True, **kwargs) -> Path:
    """保存图像，自动创建目标目录；返回最终 Path。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=dpi, bbox_inches="tight" if tight else None, **kwargs)
    return path


def style_axes(ax, grid_axis: str = "y", grid_alpha: float = 0.7) -> None:
    """统一坐标轴风格：去掉上/右边框，开启虚线网格。"""
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(True, axis=grid_axis, linestyle="--", alpha=grid_alpha)
    ax.set_axisbelow(True)


def annotate_point(ax, x, y, text: str, xytext=(0, 20), color: str = COLORS["text"],
                   fontsize: float = 10, ha: str = "center", va: str = "center",
                   weight: str = "normal", arrow: bool = True, bbox: dict | None = None,
                   zorder: int = 6):
    """在 (x, y) 处加文字标注，xytext 为相对数据点的像素偏移（offset points）。"""
    arrowprops = None
    if arrow:
        arrowprops = dict(arrowstyle="-|>", color=color, lw=1.1, shrinkA=2, shrinkB=4)
    return ax.annotate(
        text, xy=(x, y), xytext=xytext, textcoords="offset points",
        ha=ha, va=va, fontsize=fontsize, color=color, fontweight=weight,
        arrowprops=arrowprops, bbox=bbox, zorder=zorder,
    )
