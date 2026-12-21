---
name: stock-data
description: 项目内免登录股票数据获取工具。基于项目 .venv 中的 akshare 1.18.88、baostock 0.9.4、yfinance 1.9.0、mplfinance 及腾讯行情 HTTP 接口。需要拉取 A 股/港股/美股行情、日线/分钟 K 线、指数、财务、龙虎榜、涨停池、新闻公告、逐笔成交、交易日历，或查询/写入 data/ 缓存、编写 scripts/ 下选股脚本时使用。
---

# 股票数据获取（stock-data）

本机免登录（零 API key）的股票数据工具集，已按本机网络实测筛选出可用来源（2026-12-21）。

## 铁律

- **只用项目 venv 的 Python**：`.venv\Scripts\python.exe`（Python 3.10.3，相对项目根目录）。
  运行脚本统一在项目根目录下执行：
  ```powershell
  .\.venv\Scripts\python.exe scripts\your_script.py
  ```
- 全局 Python **没有**股票库（akshare / baostock / yfinance / mplfinance 已从全局卸载，勿重新全局安装）。
- 新装包只能装进 venv：
  ```powershell
  uv pip install --python .\.venv\Scripts\python.exe <包名>
  ```
  装完把版本记入 `requirements.txt`。
- **不要装 `mootdx` / `py-mini-racer`**：本机通达信 TCP 行情服务器连不通（已试并卸载）；且 `py-mini-racer` 会覆盖 akshare 依赖的 `mini-racer` 同名 `py_mini_racer` 目录。若已损坏就修复：
  ```powershell
  uv pip install --reinstall --python .\.venv\Scripts\python.exe mini-racer
  ```

## 常用脚本（优先使用）

`scripts/fetch.py` 封装了常见取数操作，以下示例均从项目根目录运行：

```powershell
.\.venv\Scripts\python.exe scripts\fetch.py <子命令> [参数]
```

| 需求 | 子命令示例 |
|---|---|
| 实时行情 + 五档 | `quote 600519 000001`（指数要带前缀：`quote sh000001`） |
| 当日分钟 K 线 | `mkline 600519 --period m1 --count 320` |
| 多日分钟 K 线 | `minute 600519 --period 5` |
| A 股历史日线（自动缓存） | `daily 600519 --start 2026-01-01 --end 2026-12-21 --adjust qfq` |
| 指数日线（自动缓存） | `index sh000001 --start 2026-01-01` |
| 当日逐笔成交 | `ticks 600519` |
| 交易日历 | `calendar --start 2026-12-01 --end 2026-12-31` |
| 财务摘要 / 财务指标 | `financial 600519 --kind abstract` / `financial 600519 --kind indicator --start-year 2025` |
| 龙虎榜明细 | `lhb --start 2026-12-15 --end 2026-12-19` |
| 涨停股池 | `ztpool --date 2026-12-18` |
| 个股新闻 | `news 600519` |
| 公告（可按代码过滤） | `notice --date 2026-12-18 --code 600519` |
| 美股 / 港股 | `yf AAPL --period 5d` / `yf 0700.HK --period 5d` |

- 通用输出参数（写在子命令之后）：`--json` 输出全部记录（机器可读）；`--all` 文本显示全部行；默认文本只显示最后 10 行。
- `daily` / `index` 自动先查 `data/` 缓存（覆盖区间即复用，`--refresh` 强制重拉），并写同名 `.meta.json` 元数据；其它子命令不缓存。
- 子命令参数看 `fetch.py <子命令> -h`；完整说明见 `scripts/README.md`。

## 目录约定

```
项目根目录
├─ scripts/       需要持久化的脚本（fetch.py 为常用取数入口）
│  └─ tmp/        临时/一次性脚本（不入库）
├─ docs/          项目相关文档：工具介绍、仓库规范、设计/调研笔记（不放报告）
├─ experiments/   每次实验一个目录：假设、配置、结果、报告与图表
├─ data/          已获取的通用数据缓存（某只股票某时段的 K 线/财务等），取数优先从这里取
├─ .agents/skills/stock-data/SKILL.md   本说明
├─ .venv/     项目虚拟环境（不要提交、不要删除）
└─ requirements.txt
```

- **取数先查 `data/`**：命中覆盖所需区间的缓存就直接用；缺失或区间不全再联网拉取并落盘。
- 缓存命名：`{market}_{symbol}_{freq}_{adjust}_{start}_{end}.csv`，例如
  `a_sh600519_daily_qfq_2026-01-01_2026-12-21.csv`（`market` ∈ `a` / `us` / `hk`，`symbol` 带市场前缀如 `sh600519` / `sz000001`）；同名 `.meta.json` 记录 `source`、区间、抓取时间等。
- 分钟线和盘中实时行情**不缓存**（易过期）；收盘后拉到的完整日线/财务可缓存。
- 选股/回测代码放 `scripts/`（临时脚本放 `scripts/tmp/`），回测报告放 `experiments/`，项目相关文档放 `docs/`。

缓存读写模板：

```python
from pathlib import Path
import pandas as pd

DATA = Path("data")   # 相对项目根目录

def cached(path: Path, fetch):
    """命中缓存直接读，否则拉取并落盘。"""
    if path.exists():
        return pd.read_csv(path)
    df = fetch()
    df.to_csv(path, index=False)
    return df
```

## 数据源可用性（本机实测）

| 来源 | 接口 | 状态 | 说明 |
|---|---|---|---|
| 腾讯 HTTP | `ifzq.gtimg.cn/appstock/app/kline/mkline` | ✅ | 当日 1/5/15/30/60 分钟 K 线 |
| 腾讯 HTTP | `qt.gtimg.cn/q=sh600519` | ✅ | 实时行情 + 五档盘口 |
| akshare · 腾讯 | `stock_zh_a_hist_tx`、`stock_zh_a_minute`、`stock_zh_index_daily_tx`、`stock_zh_a_tick_tx_js` | ✅ | A 股日线/分钟/指数/逐笔 |
| akshare · 东财 datacenter | `stock_lhb_detail_em`、`stock_zt_pool_em`、`stock_news_em`、`stock_notice_report`、`stock_financial_abstract`、`stock_financial_analysis_indicator` | ✅ | 龙虎榜/涨停池/新闻/公告/财务 |
| akshare · 日历 | `tool_trade_date_hist_sina` | ✅ | A 股交易日历 |
| baostock | `query_history_k_data_plus`、`query_profit_data`、`query_trade_dates` 等 | ✅ | 匿名 login；长历史/分钟/财务；当日数据盘后才有 |
| yfinance | `Ticker("AAPL").history(...)`、`Ticker("0700.HK")` | ✅ | 美股、港股 |
| mplfinance | `mpf.plot(...)` | ✅ | K 线出图 |
| akshare · 东财 push2 | `stock_zh_a_spot_em`、`stock_zh_a_hist`、`stock_zh_a_hist_min_em`、`stock_bid_ask_em`、`stock_individual_info_em` | ❌ 被网络挡 | 报 `RemoteDisconnected` 等 |
| akshare · 新浪 | `stock_zh_a_daily`、`stock_zh_a_spot` | ❌ 被网络挡 | 报 `ConnectionReset` 等 |
| akshare · 雪球 | `stock_individual_spot_xq` | ❌ 被网络挡 | 连接被重置 |
| 同花顺 | `q.10jqka.com.cn` | ❌ 被网络挡 | 连接被重置 |
| mootdx | 通达信行情服务器 | ❌ 连不通 | 已卸载，不留配置 |

> 判断规则：东财 **push2/push2his**（行情类）被挡，**datacenter-web**（报表类）可用；失败先对照上表确认是不是被挡的接口，不要盲目重装包或换库。

代码格式约定：腾讯/akshare 用 `sh600519`、`sz000001`、`sh000001`、`sz399001`；baostock 用 `sh.600519`。

## 常用操作（均在本机实测通过）

以下为原始接口写法，供脚本复用和排障；日常取数优先用上面的 `scripts/fetch.py`。

### 1. 实时行情 + 五档（腾讯）

```python
import requests

r = requests.get("https://qt.gtimg.cn/q=sh600519",
                 headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
f = r.content.decode("gbk").split("~")
# f[1] 名称, f[3] 最新价, f[4] 昨收, f[5] 今开, f[6] 成交量(手), f[30] 时间, f[33] 最高, f[34] 最低
# 买1..5 价/量: f[9:19]；卖1..5 价/量: f[19:29]（价与量交替）
```

### 2. 当日 1 分钟 K 线（腾讯 mkline）

```python
import requests

sym, period = "sh600519", "m1"          # period: m1 / m5 / m15 / m30 / m60
url = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
d = requests.get(url, params={"param": f"{sym},{period},,320"}, timeout=10).json()["data"][sym]
name = d["qt"][sym][1]
rows = [b[:6] for b in d[period]]       # [YYYYMMDDHHMM, 开, 收, 高, 低, 量(手)]，时间升序
```

- 标签是该根 K 线的结束时刻（09:31 这根覆盖 09:30:00~09:30:59）；另有一根 `0930` 集合竞价 bar。
- m1 单次最多约 320 根（约 1.3 个交易日）。

### 3. 多日分钟 K 线（akshare · 腾讯）

```python
import akshare as ak

df = ak.stock_zh_a_minute(symbol="sh600519", period="1", adjust="")
# period: "1" / "5" / "15" / "30" / "60"；返回约最近 1970 根
# 列: day, open, high, low, close, volume, amount
```

### 4. 历史日线（复权）

```python
import akshare as ak

df = ak.stock_zh_a_hist_tx(symbol="sh600519", start_date="20260101", end_date="20261221", adjust="qfq")
# 列: date, open, close, high, low, volume, turnover, amount
```

baostock（长历史 / 分钟 / 基本面；code 用 `sh.600519` 格式）：

```python
import baostock as bs

bs.login()  # 匿名登录，免注册；当日数据盘后才有
rs = bs.query_history_k_data_plus(
    "sh.600519", "date,open,high,low,close,volume,amount,turn,pctChg",
    start_date="2026-12-01", end_date="2026-12-21", frequency="d", adjustflag="2")
rows = []
while rs.error_code == "0" and rs.next():
    rows.append(rs.get_row_data())
bs.logout()  # 用完必须 logout
# frequency: d / 5 / 15 / 30 / 60；adjustflag: 1 后复权 / 2 前复权 / 3 不复权；字段均为字符串
```

### 5. 指数日线

```python
import akshare as ak

df = ak.stock_zh_index_daily_tx(symbol="sh000001")   # 上证指数；深证成指 sz399001；全历史约 10 秒
```

### 6. 当日逐笔成交

```python
import akshare as ak

df = ak.stock_zh_a_tick_tx_js(symbol="sh600519")
# 列: 成交时间, 成交价格, 价格变动, 成交量, 成交金额, 性质
```

### 7. 交易日历

```python
import akshare as ak

df = ak.tool_trade_date_hist_sina()   # 列 trade_date（datetime.date）
```

### 8. 财务

```python
import akshare as ak

abstract = ak.stock_financial_abstract(symbol="600519")                        # 指标 × 报告期
indicator = ak.stock_financial_analysis_indicator(symbol="600519", start_year="2025")
```

baostock 季度基本面（示例）：

```python
import baostock as bs

bs.login()
rs = bs.query_profit_data(code="sh.600519", year=2025, quarter=4)
bs.logout()
```

### 9. 龙虎榜 / 涨停股池

```python
import akshare as ak

lhb = ak.stock_lhb_detail_em(start_date="20261215", end_date="20261219")   # 龙虎榜明细
zt = ak.stock_zt_pool_em(date="20261218")                                   # 涨停股池，date 须为交易日
```

### 10. 新闻 / 公告

```python
import akshare as ak

news = ak.stock_news_em(symbol="600519")
notices = ak.stock_notice_report(symbol="全部", date="20261218")   # 全市场公告
```

### 11. 美股 / 港股（yfinance）

```python
import yfinance as yf

us = yf.Ticker("AAPL").history(period="5d")
hk = yf.Ticker("0700.HK").history(period="5d")
```

### 12. K 线出图（mplfinance）

```python
import pandas as pd
import akshare as ak
import mplfinance as mpf

df = ak.stock_zh_a_hist_tx(symbol="sh600519", start_date="20261001", end_date="20261221", adjust="qfq")
df = df.rename(columns={"date": "Date", "open": "Open", "high": "High",
                        "low": "Low", "close": "Close", "volume": "Volume"})
df["Date"] = pd.to_datetime(df["Date"])
mpf.plot(df.set_index("Date"), type="candle", mav=(5, 10), volume=True,
         savefig="docs/600519_kline.png")
```

## 排障

- 报 `RemoteDisconnected` / `ConnectionReset` / `NetworkError`：先对照「数据源可用性」表，确认是否被网络挡；被挡接口直接改用同表可用替代。
- akshare 报 `ImportError: cannot import name 'MiniRacer'`：`mini-racer` 文件被覆盖，执行上文的 `--reinstall mini-racer`。
- baostock 忘记 `logout` 会残留连接；反复调用时保持登录状态复用即可，结束后统一 logout。
- 缓存文件损坏或过期时删除对应文件重拉即可；不要手工改 `data/` 里缓存的内容。
- 免责声明：本工具仅作数据获取与研究，不构成投资建议。
