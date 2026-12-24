# scripts

放需要持久化的脚本：数据抓取/校验、选股、策略、回测、模拟盘等。

- 从仓库根目录用项目 venv 运行：`.\.venv\Scripts\python.exe scripts\<name>.py`
- 取数优先读 `data/` 缓存
- 通用数据访问方式见 `../.agents/skills/stock-data/SKILL.md`

## 常用信息获取脚本：fetch.py

`fetch.py` 封装了常见免登录数据获取操作。以下示例省略前缀 `.\.venv\Scripts\python.exe scripts\fetch.py`（均从仓库根目录运行）：

| 需求 | 命令示例 |
|---|---|
| 实时行情 + 五档（腾讯） | `quote 600519 000001`（指数带前缀：`quote sh000001`） |
| 当日分钟 K 线（腾讯 mkline） | `mkline 600519 --period m1 --count 320` |
| 多日分钟 K 线（约最近 1970 根） | `minute 600519 --period 5` |
| A 股历史日线（自动缓存） | `daily 600519 --start 2026-01-01 --end 2026-12-21 --adjust qfq` |
| 指数日线（自动缓存） | `index sh000001 --start 2026-01-01` |
| 当日逐笔成交 | `ticks 600519` |
| 交易日历 | `calendar --start 2026-12-01 --end 2026-12-31` |
| 财务摘要 / 财务指标 | `financial 600519 --kind abstract` / `financial 600519 --kind indicator --start-year 2025` |
| 龙虎榜明细 | `lhb --start 2026-12-15 --end 2026-12-19` |
| 涨停股池 | `ztpool --date 2026-12-18` |
| 个股新闻 | `news 600519` |
| 公告（可按代码过滤） | `notice --date 2026-12-18 --code 600519` |
| 美股 / 港股（yfinance） | `yf AAPL --period 5d` / `yf 0700.HK --period 5d` |

通用约定：

- 每个子命令都可加 `--json`（输出全部记录）或 `--all`（文本显示全部行）；默认文本只显示最后 10 行。
- `daily` / `index` 自动先查 `data/` 缓存，命中覆盖区间就直接读；`--refresh` 强制重拉。缓存文件名为 `{market}_{symbol}_{freq}_{adjust}_{start}_{end}.csv`，同名 `.meta.json` 记录来源、区间、抓取时间等。
- 看某个子命令的参数：`.\.venv\Scripts\python.exe scripts\fetch.py <子命令> -h`。

## T0 选股工具

> **选股范围规则（2026-12-21 定）**：只保留主板（沪市 60xxxx / 深市 00xxxx），
> 剔除创业板、科创板、北交所；`screen_t0.py` 已强制该规则，后续其他选股需求也一律只针对主板。

### t0_fetch.py：全市场快照（日线 + 基本面）

按基准交易日抓取全市场 A 股日线（前复权 OHLCV、换手率、成交额）和最新已披露基本面，缓存到 `data/`：

```powershell
.\.venv\Scripts\python.exe scripts\t0_fetch.py --date 2026-12-18
```

- 数据来源：腾讯日线 `newfqkline`（前复权）、baostock 股票池、akshare 东财业绩报表/资产负债表。
- 产出三个缓存（`symbol=all`）：
  - `data/a_all_universe_none_{as_of}_{as_of}.csv`：股票池、简称、交易状态
  - `data/a_all_daily_qfq_{start}_{as_of}.csv`：全市场日线（默认回溯 200 个自然日，约 135 个交易日）
  - `data/a_all_fundamental_none_{report_date}_{as_of}.csv`：基本面（含 TTM 净利润/营收、资产负债率、公告日期）
- 自动选择 as_of 前披露完整的报告期（例如 12 月用当年三季报，TTM = 上年年报 + 本期 − 上年同期）；
  基本面按 `公告日期 <= as_of` 过滤。
- 常用参数：`--lookback-days 200`、`--workers 12`、`--refresh`。

### screen_t0.py：按方案筛选 T0 候选池

读取快照缓存（缺失时自动调用 `t0_fetch.py` 拉取），计算流动性/波动/趋势/估值/基本面指标，
按方案过滤、打分、排序：

```powershell
.\.venv\Scripts\python.exe scripts\screen_t0.py --date 2026-12-18 --top 20
.\.venv\Scripts\python.exe scripts\screen_t0.py --date 2026-12-18 --schemes A,C --no-fetch
.\.venv\Scripts\python.exe scripts\screen_t0.py --date 2026-12-18 --out-dir experiments\2026-12-21_t0-screening
```

- 默认方案文件为 `scripts/t0_schemes.yaml`，内置 4 套方案：
  `A_高弹性活跃成长`、`B_稳健蓝筹底仓`、`C_趋势回踩波段`、`D_低估值价值修复`；
  可用 `--schemes-path` 指向实验目录里改过阈值的 YAML。
- 输出列含：行情/流动性（收盘、涨跌、成交额、20 日振幅/成交额/换手、均线偏离、20 日涨幅）、
  估值（PE_TTM、PB、市值）、基础面（ROE_TTM、营收/净利同比、毛利率、负债率、EPS/BPS/每股经营现金流等）。
- `--out-dir` 会写出各方案全部候选 CSV 和汇总 `results.json`（可直接作为实验目录）。
- 口径说明见脚本顶部文档字符串；T0 指「底仓 + 日间做T」的选股观察池，本工具不做策略与回测。

### t0_rescreen.py：二次筛选与 4 方案交集

取较早基准日（如半年前）筛选出的股票池，用较新基准日的数据、同一套方案再筛一次，并计算 4 套方案交集：

```powershell
.\.venv\Scripts\python.exe scripts\t0_rescreen.py --base-date 2026-06-18 --date 2026-12-18 --no-fetch --top 8
.\.venv\Scripts\python.exe scripts\t0_rescreen.py --base-date 2026-06-18 --date 2026-12-18 --out-dir experiments\2026-12-21_t0-rescreen-halfyear
```

- 二次筛选池 = 较早基准日 4 方案候选的并集；池内在较新基准日重跑同一套方案（仍强制仅主板）。
- 终端与 `results.json` 输出：两日各方案候选数、同方案留存数、交叉矩阵、交集明细与 Top 列表；
  另含 `set_analysis` 集合分析：两时点任意方案交集（`both_dates_any_scheme`）、两时点相同方案交集
  （`same_scheme_both_dates`）、差集（`cross_scheme_both_dates` = 任意方案交集 − 相同方案交集）、
  单日/两时点同时通过 ≥2/≥3/4 套方案（`multi_scheme.*`）。
- `--out-dir` 写出：`base_union_candidates.csv`、`base_*/rescreen_*` 各方案候选、
  `rescreen_union_candidates.csv`、`base/rescreen/current_full_4way_intersection.csv`、
  `both_dates_any_scheme.csv`、`same_scheme_both_dates.csv`、`cross_scheme_both_dates.csv`、
  `multi_scheme_H_ge2.csv`、`multi_scheme_L_ge2.csv`、`multi_scheme_both_dates_ge2.csv`、`results.json`。
- 未指定 `--no-fetch` 时，缺失的两个基准日快照会自动调用 `t0_fetch.py` 拉取。

## 盘前技术面快照：tech_levels.py

只读取 `--date` 及之前的日线（前复权，自动复用 `data/` 缓存），输出常用技术指标和关键价位，适合做盘前预案；
不会读到该日之后的行情。

```powershell
.\.venv\Scripts\python.exe scripts\tech_levels.py 603799 --date 2026-12-18
.\.venv\Scripts\python.exe scripts\tech_levels.py 603799 --date 2026-12-18 --json
```

- 输出：均线 MA5/10/20/30/60/120、MACD、RSI14、KDJ、BOLL、ATR14、量能比、枢轴 P/R1/R2/S1/S2、
  20 日波段斐波那契回撤、近期高低点、收盘 ±0.5ATR / ±ATR 区间与信号摘要。
- 盘前使用请把 `--date` 指定为上一交易日；可选 `--lookback-days 400`、`--refresh`。
- 示例：`experiments/2026-12-21_603799-preopen-plan/`（603799 2026-12-21 盘前技术预案与事后对照）。

## 近 N 日分时 T0 复盘：t0_intraday_review.py

把「盘前关键位 + 买卖执行」从单日扩展到多日：每个交易日只用前一交易日日线生成支撑/阻力，
用 5 分钟分时检验四套可执行规则（区间正T / 高开反T / 低开修复 / VWAP 偏离）与「按缺口分流」的收益。

```powershell
.\.venv\Scripts\python.exe scripts\t0_intraday_review.py 603799 --end 2026-12-21 --days 5 --sample-days 21
.\.venv\Scripts\python.exe scripts\t0_intraday_review.py 603799 --end 2026-12-21 --m5-csv experiments\xxx\603799_m5.csv --out-dir experiments\xxx
```

- 分时默认联网拉新浪 5 分钟线（约 1023 根，覆盖 ~21 个交易日）；`--m5-csv` 可复用实验目录里的快照。
- 关键位：支撑池 = {前一日最低, 枢轴 S1, 20 日 23.6% 回撤, 下方整数关口}，阻力池 = {前一日最高, 枢轴 R1, 上方整数关口}，
  取昨收上下最近一档；买/卖价再各让 0.03 元。
- 规则（含止损、收盘平仓）：A 支撑买→阻力卖（止损 0.35ATR）；B 高开 ≥+0.5% 跌破开盘价后反T（止损 +1%）；
  C 低开 ≤−0.5% 收回开盘价买（目标 昨收+0.5ATR）；D 跌破 VWAP−0.6% 买、回到 +0.6% 卖。
- 输出：逐日表（缺口、振幅、日型、各规则收益、最优理论 T0）、`results.json`、`per_day.csv`、`focus_days.csv`；
  另含「盘前区间覆盖率」（±0.5ATR / ±1ATR / S1~R1 / S2~R2）与缺口、极值时点统计，用于检验盘前方法本身。
- 示例：`experiments/2026-12-21_603799-5d-t0-framework/`（603799 近 5 日 T0 复盘与日型分流方案）。

## 多股票 T0 汇总与规则修正：t0_multi_review.py

把上一支脚本跑遍 `state/t0_focus_watchlist.csv` 的重点股，做跨票汇总、规则变体对照与参数敏感性。
5 分钟线首次运行时从新浪拉取并落盘到 `<out-dir>/per_stock/<code>/m5.csv`，之后离线复用。

```powershell
.\.venv\Scripts\python.exe scripts\t0_multi_review.py --end 2026-12-21 --out-dir experiments\xxx
.\.venv\Scripts\python.exe scripts\t0_multi_review.py --codes 603799,601168 --out-dir experiments\xxx --skip-sensitivity
```

- 规则变体：`b1000`（反T 改 10:00 收盘确认）、`b1000A`（10:00 未跌破则改挂区间正T，定稿）、
  `bdeadline`、`cvwap`、`strict`、`dual`、`aspace`、`bconf2`；参数场景见脚本顶部 `SCENARIOS`。
- 输出：`all_days.csv`（定稿参数下逐票逐日）、`scenario_summary.csv`（场景 × 规则）、`summary.json`（全量，含按日型/按股票）。
- 示例：`experiments/2026-12-21_t0-multistock-playbook/`（13 只重点股定稿策略）。

## T0 策略 v2（特征扫描 + 允许不操作）：t0_playbook_v2.py

在 `t0_multi_review.py` 的产物（`all_days.csv` + `per_stock/<code>/m5.csv`）之上做二次分析，**不重跑分时模拟**，一次约 20 秒：

```powershell
.\.venv\Scripts\python.exe scripts\t0_playbook_v2.py `
  --playbook-dir experiments\2026-12-21_t0-multistock-playbook `
  --out-dir experiments\2026-12-21_t0-playbook-v2-winrate --end 2026-12-21
```

- 特征：把「前一交易日」的日线状态（MA5/20/60 位置、5/10/20 日动量、ATR 分位、量能比、20 日区间位置、RSI、
  池内平均涨跌与站上 MA20 比例）贴到每个股票日；另取腾讯快照的静态 PE/PB/市值（仅横截面，无历史序列）。
- 单变量分档扫描（阈值先验给定，不按结果调）：低开 C / 平开 A / 高开 B 三个人群 × 16 个特征 → `feature_scan.csv`。
- 规则变体：C 的 `exit10`（10:00 回落即平）、`conf10`（10:00 确认入场）、区间正T 空间门槛 0.3~0.8 ATR、
  低开日 `ma20up` / `trend_ok` / `no_panic` / `gap_deep` / `pool_nomild`、高开日 `nofade`、C 目标 0.4/0.5/0.8 ATR、
  以及按 PE ≤ 15 的子票池。
- 指标口径：名义胜率 + **净胜率**（单笔 > 0.12% 成本的占比）+ 单票净收益（跨票池可比），并给亏损笔数、亏损合计、
  最差单笔、最差单日、近 5 日窗口。
- 输出：`variant_summary.csv`、`feature_scan.csv`、`all_days_v2.csv`、`v2_trade_detail.csv`、
  `fundamentals_snapshot.csv`、`results.json`、`figures/`（4 张）。
- 示例：`experiments/2026-12-21_t0-playbook-v2-winrate/`（胜率 64.3%→69.7%/77.1% 的两档方案）。

## 费用模型：fees.py

所有实验的收益折算都用这一个模块，不要在各脚本里硬编码费率。

```powershell
.\.venv\Scripts\python.exe scripts/fees.py    # 打印各场景的分项成本
```

- 构成：佣金万 3（买卖各一次，最低 5 元/笔）+ 印花税 0.05%（仅卖出）+ 过户费万 0.1（买卖各一次）。
- 常量：`COST_BASE`（0.112%，单笔 ≥1.67 万、不计滑点）、`COST_SMALL`（0.152%，单笔 1 万触发最低佣金）、
  `COST_BASE_SLIP`（0.152%，+双边 0.02% 滑点）、`COST_STRESS`（0.212%，万 5 佣金 + 0.03%/边滑点）。
- 函数：`round_trip_cost_pct(notional, slippage_per_side=...)`、`breakdown(notional, ...)`（返回分项百分比）。
- 改政策（如印花税调整）只改本文件一个常量，所有引用它的脚本与报告同步。

## 市场上下文：market_context.py

大盘 / 中证行业 / 主题指数 + 池内宽度的统一取数入口（缓存优先，腾讯 → 新浪自动回退）。

```powershell
.\.venv\Scripts\python.exe scripts/market_context.py --pool            # 昨收后的市场状态
.\.venv\Scripts\python.exe scripts/market_context.py --now             # 叠加实时快照，算今日各指数缺口
.\.venv\Scripts\python.exe scripts/market_context.py --groups 宽基 --json
```

- 内置 20 个指数（宽基 6 / 中证行业 10 / 主题 4）与 `POOL_SECTOR`（13 只票 → 对应板块指数）。
- 指标：前日涨跌、当日缺口、5/20 日动量、距 20 日高点回撤；`--pool` 附带 13 只的涨跌家数与宽度。
- `alerts()` 输出纪律提示（如上证单日跌 ≤ −1.5% → 次日低开不做多T），规则来自
  `experiments/2026-12-21_000969-diagnosis-and-market-filter/`。
- 渠道可用性：腾讯 ifzq ✓、新浪 ✓、腾讯实时 ✓；中证官网、东财 `push2*`、akshare `*_em` 在本环境不可用（已写入模块注释）。

## 全市场宽度：market_breadth.py

用 dpyt.org（大盘云图，原始数据来自东方财富/腾讯）的公开 API 取全市场 5,500+ 只的涨跌幅与成交额，
替代原来「13 只池内宽度」的小样本口径。

```powershell
python3 scripts/market_breadth.py            # 文本摘要
python3 scripts/market_breadth.py --save     # 另存 data/breadth_YYYY-MM-DD_HHMM.json
python3 scripts/market_breadth.py --json     # 机器可读
```

- 接口：`/api/heatmap/overview?period=day`（指数与分布）、`...&section=distribution`（涨跌家数）、
  `...&section=turnover`（成交额与环比）、`/api/heatmap/quotes?period=day&market=all`（全市场逐票）。
- 输出：宽度、涨停/跌停家数、中位涨跌、等权涨跌、成交额与环比、前 10% 股票成交额占比、
  市值加权与等权之差（大小盘分化）。
- **只有涨跌幅和成交额，没有主力/大单净流入**；"资金流"只能用成交额与涨跌方向做代理，
  不能替代龙虎榜或主力净额。`period` 仅 `day` / `year` 可用，接口不提供行业字段
  （申万分组只在前端渲染）。
- 用途：盘前/盘中/收盘三点采样，与 `market_context.py` 的池内宽度互相校验；
  今天（12-24 13:44）全市场宽度 49.4%，而 13 只重点股开盘宽度 92.3%，小样本失真明显。

## T0 条件单：t0_orders.py

把定稿规则翻译成「今天照抄就能挂」的价格，并按每日笔数上限给出执行顺序（面向兼职操作）。

```powershell
.\.venv\Scripts\python.exe scripts/t0_orders.py                       # 盘前：13 只的三档预案
.\.venv\Scripts\python.exe scripts/t0_orders.py --now                 # 开盘后：按今日缺口直接给动作
.\.venv\Scripts\python.exe scripts/t0_orders.py --now --max-orders 2  # 每天最多 2 笔
```

- 输出：优先级、昨收、ATR、支撑/阻力、平开买/卖、反T回补、低开修复目标、空间（ATR 倍数）、当日动作。
- 内置 `EXCEPTIONS`（000969 只做高开反T）；`--max-orders` 按「低开修复 > 高开反T > 平开区间」排序截断。
- 依赖 `data/` 日线缓存；缺数据会提示先跑 `scripts/fetch.py daily <code>`。
- 频率取舍的实验见 `experiments/2026-12-21_t0-lowfreq-mode/`（每天 2 笔：胜率 70.6%、月 +25.7%）。

## 消息面聚合：stock_news.py

资讯 / 公告 / 股吧 / 商品期货四源聚合。脚本只取原始文本，**判断由 agent 读后给出**——这是相对量化的核心差异。

```powershell
.\.venv\Scripts\python.exe scripts\stock_news.py 601168 --pages 4 --days 120 --futures CU0,ZN0
.\.venv\Scripts\python.exe scripts\stock_news.py 601168 --only notice,news --json
```

- 渠道：新浪个股资讯、新浪公司公告、东财股吧（页面内嵌 JSON，含阅读/评论数）、新浪内盘期货（沪铜回溯 2005）。
- 不可用：雪球（验证码）、财联社/金十（404 或非 JSON）、巨潮/上交所（需登录）、东财 push2*。
- `--futures` 会给商品 1/5/21/252 日涨跌与近 2 年分位，用于判断「商品周期位置」。
- 案例（601168 的信息面增量与四条事件规则）见 `experiments/2026-12-21_601168-info-edge/`。

## 环境恢复：bootstrap_env.sh

仓库被重建或 `.venv` 丢失后执行，自动切回 `trae/agent-ueGNQL` 分支并用系统包重建 venv：

```bash
bash scripts/bootstrap_env.sh
```

## 画图工具



基础工具在 `plot_utils.py`：`setup_matplotlib()`（Agg 后端 + 中文字体）、`COLORS`（A 股红涨绿跌配色）、
`save_figure()`、`style_axes()`、`annotate_point()`；依赖 `matplotlib==3.10.9`（见 `../requirements.txt`）。
中文字体自动选择：Windows 微软雅黑 / Linux Noto Sans CJK / 都缺失时回退 DejaVu Sans（中文会显示为方框）。
后续分时图 / K 线图 / 收益曲线等脚本均可复用。

### plot_intraday.py：分时图 + T0 买卖点标记

```powershell
# 直接联网拉当日 m1 并出图（默认保存 scripts/tmp/<code>_<date>_intraday.png）
.\.venv\Scripts\python.exe scripts\plot_intraday.py --code 603799 --date 2026-12-21

# 从已保存的分钟线 CSV + 标注 JSON 出图
.\.venv\Scripts\python.exe scripts\plot_intraday.py --code 603799 --name 华友钴业 --date 2026-12-21 `
  --csv experiments\2026-12-21_603799-intraday-t0\603799_m1_2026-12-18_to_2026-12-21.csv `
  --marks experiments\2026-12-21_603799-intraday-t0\marks.json `
  --out experiments\2026-12-21_603799-intraday-t0\figures\603799_2026-12-21_intraday_t0.png
```

- 画：分时价（1 分钟收盘）、均价线 VWAP、昨收线、左侧价格 / 右侧涨跌幅、成交量柱（红涨绿跌）。
- CSV 列：`time, open, high, low, close, volume`；`time` 支持 `YYYYMMDDHHMM` 或日期时间字符串；
  昨收默认取同一份数据前一交易日最后一根收盘价，也可用 `--prev-close` 指定。
- 标注 JSON（`--marks`）字段：
  `marks`（`time` / `price` / `side`: buy|sell / `label` / `note` / `primary` / `offset` / `ha`）、
  `bands`（持有窗口底色）、`levels`（水平参考线）、`volume_notes`（成交量柱文字）、`notes` / `footnote`。
- 输出统计可用 `--json`；完整示例见 `experiments/2026-12-21_603799-intraday-t0/`。

## 临时脚本与实验脚本

- 一次性探索、调试用的脚本放 `scripts/tmp/`（该目录内容已被 `.gitignore` 忽略，不入库），可随时清理。
- **实验专用、重跑后要能复现图表/结果的脚本放 `experiments/YYYY-MM-DD_xxx/scripts/` 并入库**
  （例：`experiments/2026-12-21_t0-multistock-playbook/scripts/plot_t0_multi.py`）。
  这类脚本的路径不能依赖 cwd，统一写成：
  `ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())`，
  之后从仓库根目录直接 `python experiments/<...>/scripts/<脚本>.py` 即可复现。
- 需要长期保留、跨实验复用的脚本移出 `tmp/`，按上面的正式脚本管理。

## fetch_intraday.py —— 多尺度分钟 K 线

```bash
.venv/bin/python scripts/fetch_intraday.py 601168 002156 --scales 15,30,60
.venv/bin/python scripts/fetch_intraday.py 601168 --scales 5 --refresh   # 覆盖更新
```

- 源：新浪 `CN_MarketDataService.getKLineData`，单次上限 **1023 根**，所以尺度越粗覆盖越久：
  5 分钟 ≈ 22 个交易日、15 分钟 ≈ 64、30 分钟 ≈ 128、60 分钟 ≈ 256（约一年）。
- 30 分钟 K 的时间戳是结束时间，第一根 `10:00` 的收盘价 = 10:00 价，**可直接用于 T0 的 10:00 决策回测**。
- 落盘 `data/a_<sym>_min<scale>_<start>_<end>.csv` + `.meta.json`（记录来源、区间、根数、抓取时间）。
- 想要长窗口 5 分钟，只能每天 `--refresh` 滚动累积（过去的拿不回来）。
- 其他渠道现状：腾讯 5 分钟最多 640 根（13 天）且不支持按日期回溯；同花顺分钟线只给最近 140 根；
  东财/巨潮/网易/雪球在本环境不可达；yfinance 被限流。

## t0_forecast.py｜盘前 / 收盘后的概率预测

给定条件查历史频率，回答「值不值得为某个机会提前建仓」「今天午后还会不会延续」。

```bash
python scripts/t0_forecast.py                    # 盘前：用昨日收盘预测今日缺口
python scripts/t0_forecast.py --date 2026-12-23  # 盘中/收盘后：实时价预测尾盘+明日缺口
python scripts/t0_forecast.py --no-live          # 无网络
```

- 次日缺口：单票 1 年日线，条件 = 今日涨幅档（±1%/±3%），输出高开 ≥1.2%、低开 ≤−1.25% 的概率。
- 当日尾盘：21 天 × 13 只 5 分钟（273 股票日），条件 = 10:00 相对开盘位置档，输出之后到收盘的均值与涨跌概率。
- 输出 `experiments/2026-12-22_forecast-tool/forecast_<date>.csv`；方法与非单调规律见 `docs/premarket-probability-forecast.md`。
