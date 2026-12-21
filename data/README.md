# data

缓存已获取的通用行情数据，取数时优先从这里取。

命名约定：`{market}_{symbol}_{freq}_{adjust}_{start}_{end}.csv`（后续可扩展为按周期分区的 Parquet）

- 示例：`a_600519_daily_qfq_2026-01-01_2026-12-21.csv`
- `market`：`a` / `us` / `hk`
- 分钟线与盘中实时行情易过期，不缓存；收盘后的完整日线/财务可缓存
- 每份缓存需记录来源、抓取时间、复权口径（manifest 或实验 spec）
- 暂不引入数据库，文件为主
- 缓存读取/写入方式见 `../.agents/skills/stock-data/SKILL.md`
