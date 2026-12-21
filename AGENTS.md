# AGENTS.md

本仓库是给 agent 使用的股票策略实验记录库。开始工作前先读本文件、`README.md` 和 `INDEX.md`（文档与报告索引）。

## 工作约定

- 所有脚本使用项目 venv（从仓库根目录运行）：`.venv\Scripts\python.exe`；不要全局安装包。
- 取数前先查 `data/` 缓存，命中所需区间就直接用；缺失或区间不全再联网拉取并落盘。常用取数优先走 `scripts/fetch.py`（`daily` / `index` 自动读写缓存）。
- 数据缓存记录来源、区间、抓取时间、复权口径；每个实验在 `spec.md` 中固化所用数据快照信息。
- **收益一律给扣费后数字**：费用统一引用 `scripts/fees.py`（佣金万 3 双边、最低 5 元/笔 + 印花税 0.05% 仅卖出
  + 过户费万 0.1 双边 = 往返 0.112%），`report.md` 里未扣费与扣费后必须并列，并说明是否计滑点；
  不要再在各脚本里硬编码费率。
- 持久化脚本放 `scripts/`；项目相关文档放 `docs/`；回测报告和实验结论只放 `experiments/`。
- 文档 / 报告索引是 `INDEX.md`（持续维护）：新增、改名或删除 `docs/` 文档，新增实验报告或修订报告结论时，必须在同一轮改动里同步更新 `INDEX.md`（新增行、一句话摘要与日期）；只加文件不改索引视为未完成。
- 一次性/临时脚本放 `scripts/tmp/`（不入库）；需要长期保留、会被多个实验复用的脚本放 `scripts/`。
- **离线复现优先**：某个实验专用、且重跑后要能复现图表/结果的脚本，放 `experiments/YYYY-MM-DD_xxx/scripts/` 并一起入库；
  这类脚本内部的路径必须**不依赖 cwd**，统一用
  `ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts").is_dir() and (p / "experiments").is_dir())`，
  再基于 `ROOT / "experiments/..."` 取文件。`data/` 缓存默认入库（体积策略见 `data/README.md`）。
- 每次实验单独建目录：`experiments/YYYY-MM-DD_简短名称/`，至少包含：
  - `spec.md`：假设、规则、数据区间与来源
  - `config.yaml`：可执行参数
  - `results.json`：指标结果
  - `report.md`：结论与图表说明
  - `figures/`：图表（可选）
  - `scripts/`：该实验专用的复现脚本（可选，需入库）
- 存储先文件化：行情用文件缓存（CSV / Parquet），实验记录用 YAML / JSON / Markdown；暂不建数据库。
- 当前阶段先不实现 T0 策略与回测，后续再按实验目录留档；规划见 `README.md`。
- 选股范围规则（2026-12-21 定）：**只保留主板**（沪市 60xxxx / 深市 00xxxx），剔除创业板（30xxxx）、科创板（688/689）、北交所；后续其他选股 / 策略需求也一律只针对主板。
- T0 重点关注股票（2026-12-21 定）：`docs/t0-focus-watchlist.md` 中的 13 只主板股（两时点都同时通过 ≥2 套方案）为长期重点关注名单，**列表顺序即优先级**；机器可读副本在 `state/t0_focus_watchlist.csv`，后续分析 / 推荐优先围绕该名单与顺序展开。
