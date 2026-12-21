# stock

给 agent 用的个人股票策略实验记录库。

用于保存和探索各种股票买卖方案：

- **工具**：免登录行情数据获取、本地缓存，以及后续的回测 / 模拟盘工具
- **方案**：选股规则、交易策略与参数
- **实验记录**：每次测试的假设、配置、结果与报告
- **模拟盘**：前向模拟交易的账户与成交记录（后续）

目标是让每一次尝试都可复现、可追溯、可比较。

## 目录

| 目录 | 用途 |
|---|---|
| `scripts/` | 持久化脚本：数据抓取、选股、策略、回测、模拟盘等（临时脚本放 `scripts/tmp/`，不入库） |
| `docs/` | 项目相关文档：工具介绍、仓库规范、设计 / 调研笔记（不放回测报告） |
| `experiments/` | 每次实验一个目录：假设 / 配置 / 结果 / 报告 / 图表 |
| `data/` | 行情数据缓存，取数优先从这里取 |
| `state/` | 持久化状态：T0 重点关注股票（`t0_focus_watchlist.csv`）、后续模拟盘账户与成交记录 |
| `.agents/skills/` | 给 agent 的技能说明（如 `stock-data`、`stock-panel`） |

文档与报告总索引（持续维护）见 `INDEX.md`。

## 当前状态

- 数据工具与缓存规范已就绪，见 `.agents/skills/stock-data/SKILL.md`；仅使用项目 `.venv`，不全局安装。
- 实验记录采用文件形式（Markdown / JSON / YAML），暂不引入数据库。
- T0 选股工具与方案已就绪：`scripts/t0_fetch.py`（全市场日线 + 基本面快照）、
  `scripts/screen_t0.py` + `scripts/t0_schemes.yaml`（4 套选股方案），示例实验见
  `experiments/2026-12-21_t0-screening/`。
- T0 重点关注股票（13 只，按优先级排序）见 `docs/t0-focus-watchlist.md`，机器可读副本
  `state/t0_focus_watchlist.csv`。
- 画图工具：`scripts/plot_intraday.py`（分时图 + 买卖点标记，可读取分钟 CSV 与 marks JSON）、
  `scripts/plot_utils.py`（中文字体 / A 股配色 / 坐标轴 / 标注），依赖 `matplotlib==3.10.9`；
  示例见 `experiments/2026-12-21_603799-intraday-t0/`。
- 盘前技术快照工具：`scripts/tech_levels.py`（只用截至指定日期的日线，输出指标、枢轴、回撤与 ATR 区间），
  示例见 `experiments/2026-12-21_603799-preopen-plan/`。
- 待办：T0 操作策略、历史回测、前向模拟盘。

## 快速开始

从仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe scripts\fetch.py quote 600519
.\.venv\Scripts\python.exe scripts\fetch.py daily 600519 --start 2026-01-01
.\.venv\Scripts\python.exe scripts\t0_fetch.py --date 2026-12-18
.\.venv\Scripts\python.exe scripts\screen_t0.py --date 2026-12-18 --top 20
.\.venv\Scripts\python.exe scripts\plot_intraday.py --code 603799 --date 2026-12-21
.\.venv\Scripts\python.exe scripts\tech_levels.py 603799 --date 2026-12-18
```

常用取数子命令见 `scripts/README.md`，数据接口与缓存用法见 `.agents/skills/stock-data/SKILL.md`。agent 工作约定见 `AGENTS.md`。
