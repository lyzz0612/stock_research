# data

缓存已获取的通用行情数据，取数时优先从这里取。

命名约定：`{market}_{symbol}_{freq}_{adjust}_{start}_{end}.csv`

- 示例：`a_sh600519_daily_qfq_2026-01-01_2026-12-21.csv`（`symbol` 带市场前缀，避免指数与个股重名）
- `market`：`a` / `us` / `hk`；`freq`：`daily` / `index_daily` / `1m` / `5m` 等；`adjust`：`qfq` / `hfq` / `none`
- 同名 `.meta.json` 记录 `source`、`market`、`symbol`、`freq`、`adjust`、`start`、`end`、`rows`、`columns`、`fetched_at`（由 `scripts/fetch.py` 写入）
- 分钟线与盘中实时行情易过期，不缓存；收盘后的完整日线/财务可缓存
- 暂不引入数据库，文件为主
- 常用脚本见 `../scripts/README.md`，数据接口与缓存用法见 `../.agents/skills/stock-data/SKILL.md`

## 全市场 T0 选股快照（`scripts/t0_fetch.py` 产出）

`symbol` 固定为 `all`，一次性缓存全市场数据：

- `a_all_universe_none_{as_of}_{as_of}.csv`：股票池（代码、简称、交易状态）
- `a_all_daily_qfq_{start}_{as_of}.csv`：全市场日线，列 `symbol, code, date, open, high, low, close, volume, turnover, amount`
  （`volume` 单位股，`turnover` 为 %，`amount` 为元，价格前复权；来源腾讯 `newfqkline`）
- `a_all_fundamental_none_{report_date}_{as_of}.csv`：业绩报表 + 资产负债表 + 计算好的 TTM 营收/净利润
  （来源 akshare 东财 datacenter；`announce_date <= as_of` 过滤）

示例：`a_all_daily_qfq_2026-06-01_2026-12-18.csv`、`a_all_fundamental_none_2026-09-30_2026-12-18.csv`。
这些缓存会被 `scripts/screen_t0.py` 读取；过期或换基准日时用 `scripts/t0_fetch.py --date ...` 重新生成。

## 体积与入库策略（离线复现优先）

`data/` **不在 `.gitignore` 里，缓存默认入库**，目的是 clone 下来不联网也能复跑实验。

| 类型 | 单份体积 | 当前占用 | 是否入库 |
|---|---|---|---|
| 个股日线（1 只 × 1~1.5 年） | 20~30KB | 13 只合计 312KB | ✅ 入库 |
| 个股 5 分钟线（1 只 × 21 日） | ~150KB | 13 只合计 1.9MB，落在实验目录 `per_stock/<code>/` 下 | ✅ 入库 |
| 全市场日线快照（约 5000 只 × 半年） | 30~50MB | 用完即删 | ⚠️ 默认不入库（`.gitignore` 排除） |
| 全市场财务快照（TTM 营收/净利润） | 3~8MB | 同上 | ⚠️ 默认不入库 |

- 判断标准：**单文件 < 1MB、总量 < 50MB 直接入库**；超过就压缩成 Parquet、或按需重拉，
  并在对应实验的 `spec.md` 里写清「一条命令重建」的取数指令。
- 全市场快照需要离线复现时：`.venv/bin/python scripts/t0_fetch.py --date <基准日>` 重拉，
  或 `git add -f data/a_all_daily_*.csv` 显式入库（会永久留在 git 历史里，慎用）。
- 收盘后可复现的完整日线/财务**优先入库**；盘中快照、过期一分钟线不入库（重拉成本低、时效性强）。

