# 文档与报告索引

给 agent 用的仓库文档、实验报告总目录。开始工作前先扫一遍这里，再进入具体文件。

> **持续维护约定**：本文件是文档与实验报告的权威索引。
> 新增、改名、删除 `docs/` 下的文档，或新增实验报告、修订报告结论时，
> 必须在同一轮改动里同步更新本文件；只加文件不改索引视为未完成。
> 历史实验不删行：作废或归档的在「状态」列标注，保留可追溯性。

## 入口与规范

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 仓库定位、目录结构、当前状态、快速开始 |
| [AGENTS.md](AGENTS.md) | agent 工作约定（venv、取数缓存、目录归属、实验结构、主板规则） |
| [scripts/README.md](scripts/README.md) | `fetch.py` 取数子命令、T0 选股工具（`t0_fetch.py` / `screen_t0.py` / `t0_rescreen.py`）、盘前技术快照（`tech_levels.py`）、分时 T0 复盘（`t0_intraday_review.py` / `t0_multi_review.py`）、T0 策略 v2（`t0_playbook_v2.py`）、画图工具（`plot_intraday.py` / `plot_utils.py`）用法 |
| [data/README.md](data/README.md) | 行情缓存命名、`meta.json` 字段、全市场快照说明 |
| [experiments/README.md](experiments/README.md) | 实验目录结构与文件要求 |
| [docs/README.md](docs/README.md) | `docs/` 用途说明 |
| [state/README.md](state/README.md) | `state/` 持久化状态说明（T0 重点关注股票 CSV、后续模拟盘） |
| [stock-data SKILL](.agents/skills/stock-data/SKILL.md) | 数据接口清单与缓存读写规范（写脚本、取数前先读） |
| [stock-panel SKILL](.agents/skills/stock-panel/SKILL.md) | 多子 agent 股票分析编队（分析角度、证据口径、汇总格式） |

## 项目文档（docs/）

| 日期 | 文档 | 类型 | 摘要 |
|---|---|---|---|
| 2026-12-21 | [GitHub 股票分析类 subagent / skill 调研](docs/github-股票分析subagent调研.md) | 调研 | 拆解 TradingAgents、ai-hedge-fund、claude-trading-skills 的角色划分、编排方式与输出结构；给出子 agent brief 模板与不照搬清单，并落地为 `stock-panel` 技能 |
| 2026-12-21 | [T0 重点关注股票](docs/t0-focus-watchlist.md) | 关注名单 | 2026-12-21 定的 13 只主板股（两时点都同时通过 ≥2 套方案），列表顺序即优先级；机器可读副本 `state/t0_focus_watchlist.csv` |

## 实验报告（experiments/）

实验目录统一为 `experiments/YYYY-MM-DD_简短名称/`，必含 `spec.md` / `config.yaml` / `results.json` / `report.md`。

| 日期 | 实验 | 数据基准日 | 状态 | 结论摘要 |
|---|---|---|---|---|
| 2026-12-21 | [T0 选股方案筛选](experiments/2026-12-21_t0-screening/report.md)（[spec](experiments/2026-12-21_t0-screening/spec.md)） | 2026-12-18 | 已出报告；策略与回测未做 | 4 套主板 T0 候选方案：A 高弹性 143 只、B 稳健蓝筹 62 只、C 趋势回踩 19 只、D 低估值 57 只；建议 A+C 进攻、B 求稳、D 价值，实盘前做公告/新闻/财务二次核查 |
| 2026-12-21 | [T0 选股二次筛选与 4 方案交集](experiments/2026-12-21_t0-rescreen-halfyear/report.md)（[spec](experiments/2026-12-21_t0-rescreen-halfyear/spec.md)） | 2026-06-18 → 2026-12-18 | 已出报告；策略与回测未做 | 半年前 4 方案并集 227 只；两时点任意方案交集 102 只、同方案交集 93 只、差集（跨方案留存）9 只；上周 41 只 / 半年前 49 只同时通过 ≥2 方案，两时点都 ≥2 方案的有 13 只（已定为 T0 重点关注股票，顺序即优先级）；4 方案交集仅华友钴业（603799） |
| 2026-12-21 | [603799 分时 T0 时机复盘](experiments/2026-12-21_603799-intraday-t0/report.md)（[spec](experiments/2026-12-21_603799-intraday-t0/spec.md)） | 2026-12-21（分时） | 已出报告；单日个案复盘 | 603799 当日最优 T0 为正T：10:44 低吸 33.37 → 13:41 高抛 34.09（收 34.06），极值 +2.16% / 收盘 +2.07%；10:49 站回均价确认买入仍 +1.49%；备选反T 09:49→10:44 +0.78%、13:41→14:49 +0.77%；需底仓、未计税费 |
| 2026-12-21 | [603799 开盘前技术位与实盘捕捉预案](experiments/2026-12-21_603799-preopen-plan/report.md)（[spec](experiments/2026-12-21_603799-preopen-plan/spec.md)） | 2026-12-18（盘前）→ 2026-12-21（实际） | 已出报告；单日个案复盘 | 盘前（仅用 12-18 日线）偏弱缩量，支撑 33.32–33.42、第一阻力 34.05–34.10；12-21 实际最低 33.37、最高 34.09、收 33.84，命中支撑/阻力/枢轴 P 与 ±0.5ATR 区间（预案 A）；执行转成盘前限价区+确认：33.38 买→34.08 卖 +2.10%，右侧确认 33.56→34.08 +1.55%；无放量突破，仍属缩量修复 |
| 2026-12-21 | [603799 近 5 日 T0 复盘与日型分流方案](experiments/2026-12-21_603799-5d-t0-framework/report.md)（[spec](experiments/2026-12-21_603799-5d-t0-framework/spec.md)） | 2026-12-15 → 2026-12-21（5 日，扩展样本 21 日） | 已出报告；规则复盘，未做参数敏感性与多票验证 | 近 5 日分属 3 类日型：单一「支撑买/阻力卖」+2.15%（4 笔），按缺口分流（高开反T/低开修复/平开区间）5 天全胜累计 +7.14%；21 日样本分流 16 笔、胜率 62.5%、累计 +9.40%，VWAP 偏离规则扣费后为负；盘前方法改为缺口情景树 + 阻力加整数关口 + 区间用 ±1ATR（±0.5ATR 仅覆盖 14% 交易日），并给出 603799 专属 T0 操作手册与 12-22 盘前模板 |
| 2026-12-21 | [13 只重点股 T0 定稿策略（日型分流跨票验证）](experiments/2026-12-21_t0-multistock-playbook/report.md)（[spec](experiments/2026-12-21_t0-multistock-playbook/spec.md)） | 2026-11-21 → 2026-12-21（13 只 × 21 日 = 273 个股票日） | 已出报告；定稿规则 + 17 场景参数敏感性，未做样本外验证 | 日型分流跨票成立：低开修复 63 笔胜率 87.3%/均值 +1.83%，低开续跌 27 笔胜率 3.7%/均值 −0.45%（结构性成本）；新增两条规则（反T 改 10:00 收盘确认、10:00 未跌破则改挂区间正T）把累计从 +127.7% 提到 +146.4%（207 笔、胜率 64.3%、+0.71%/笔、最差单日 −2.29%），扣费后 +121.6%；低开修复目标由 0.5ATR 改 0.6ATR；否决 aspace/cvwap/dual/bconf2 等 8 个候选；13 只全部为正，弱票 000969、601233 出降级规则；附 12-22 盘前三档位模板 |
| 2026-12-21 | [13 只重点股 T0 策略 v2（允许不做 + 估值门槛）](experiments/2026-12-21_t0-playbook-v2-winrate/report.md)（[spec](experiments/2026-12-21_t0-playbook-v2-winrate/spec.md)） | 2026-11-23 → 2026-12-21（复用 v1 的 273 个股票日 + 5 分钟线，C 退出精确重算） | 已出报告；规则增量验证，未做样本外 | 胜率（**扣费后仍盈利**口径）63.3%→**68.1%**（名义 64.3%→69.7%；13 只，加「区间空间≥0.5ATR 才做 / 前日跌超2% 不反T / 池内阴跌不做低开C」），亏损笔数 74→36、亏损合计 −63.2%→−24.2%、单票净收益 9.35%→9.12%；再把票池收到 PE(TTM)≤15 的 8 只（v2-B）胜率 **77.1%**、亏损 −11.8%，但静态 PE 有 in-sample 偏差；日线状态特征对「低开续跌」无稳定区分力，C 的 10:00 早退/确认入场均被否决；附 12-22 空间检查表（仅 3 只够 0.5ATR） |

## 索引更新记录

| 日期 | 变更 |
|---|---|
| 2026-12-21 | 建立本索引；收录 1 篇项目文档、1 份实验报告 |
| 2026-12-21 | 收录 T0 选股二次筛选与 4 方案交集实验报告；scripts 目录新增 `t0_rescreen.py` |
| 2026-12-21 | 修订 T0 二次筛选报告：补充两时点交集/差集/多方案集合分析（102 / 93 / 9 / 13 只） |
| 2026-12-21 | 新增 T0 重点关注股票持久化记录：`docs/t0-focus-watchlist.md` + `state/t0_focus_watchlist.csv`（13 只，按优先级） |
| 2026-12-21 | 新增画图基础工具 `scripts/plot_utils.py`、`scripts/plot_intraday.py` 与依赖 `matplotlib==3.10.9`；收录 603799 分时 T0 时机复盘实验报告 |
| 2026-12-21 | 新增盘前技术快照工具 `scripts/tech_levels.py`；收录 603799 开盘前技术位与实盘捕捉预案实验报告；新增 603799 日线缓存（2025-11-13～2026-12-18） |
| 2026-12-21 | 新增近 N 日分时 T0 复盘工具 `scripts/t0_intraday_review.py`；收录 603799 近 5 日 T0 复盘与日型分流方案实验报告（含 21 日扩展样本、`per_day.csv` / `focus_days.csv` / 5 日分时图）；日线缓存更新至 2026-12-21；`plot_utils.py` 中文字体补充 Linux Noto Sans CJK |
| 2026-12-21 | 新增多股票 T0 汇总脚本 `scripts/t0_multi_review.py`（跨票汇总 + 规则变体 + 参数敏感性）；收录 13 只重点股 T0 定稿策略实验报告（含 `all_days.csv` / `scenario_summary.csv` / 4 张图 / 12-22 盘前三档位）；补齐 12 只重点股日线缓存（2025-09-01～2026-12-21） |
| 2026-12-21 | 新增 T0 策略 v2 脚本 `scripts/t0_playbook_v2.py`（日线状态特征扫描 + 估值门槛 + 「允许不操作」变体）；收录 v2 实验报告（胜率 64.3%→69.7%/77.1%，含 `variant_summary.csv` / `feature_scan.csv` / `fundamentals_snapshot.csv` / 4 张图 / 12-22 空间检查表）；`scripts/README.md` 补该脚本用法 |
| 2026-12-21 | 离线复现约定：`data/` 缓存默认入库（个股日线+5分钟线，全市场快照仍忽略，见 `data/README.md`）；实验专用复现脚本改放 `experiments/<实验>/scripts/` 并入库（`plot_t0_multi.py`、`build_results.py`、`plot_5d_t0.py` 已迁入）；同步更新 `AGENTS.md`、`scripts/README.md`、两份 spec 的产出说明 |
| 2026-12-21 | 统一费用模型 `scripts/fees.py`：佣金万3双边（最低5元/笔）+ 印花税0.05%仅卖出 + 过户费万0.1双边 = 往返 0.112%，另给 0.152%/0.212% 两档压力；v2 报告新增「费用口径」章节并重算全部扣费后数字（v1 +123.2%、v2-A +119.5%、v2-B +71.4%）；v1 报告加口径注记；`AGENTS.md` 约定收益一律给扣费后数字 |
| 2026-12-21 | 胜率口径改为「扣费后仍盈利才算胜」：v2 报告主表换成扣费后胜率（v1 63.3% / v2-A 68.1% / v2-B 74.3%，名义值并列），新增 13 只分票逐只扣费后胜率表与四档成本下的胜率对照；`t0_playbook_v2.py` 的分票输出增加 `net_win/mean_net/total_net` |
