# AGENTS.md

本仓库是给 agent 使用的股票策略实验记录库。开始工作前先读本文件和 `README.md`。

## 工作约定

- 所有脚本使用项目 venv（从仓库根目录运行）：`.venv\Scripts\python.exe`；不要全局安装包。
- 取数前先查 `data/` 缓存，命中所需区间就直接用；缺失或区间不全再联网拉取并落盘。
- 数据缓存记录来源、区间、抓取时间、复权口径；每个实验在 `spec.md` 中固化所用数据快照信息。
- 持久化脚本放 `scripts/`；项目相关文档放 `docs/`；回测报告和实验结论只放 `experiments/`。
- 每次实验单独建目录：`experiments/YYYY-MM-DD_简短名称/`，至少包含：
  - `spec.md`：假设、规则、数据区间与来源
  - `config.yaml`：可执行参数
  - `results.json`：指标结果
  - `report.md`：结论与图表说明
  - `figures/`：图表（可选）
- 存储先文件化：行情用文件缓存（CSV / Parquet），实验记录用 YAML / JSON / Markdown；暂不建数据库。
- 当前阶段先不实现 T0 策略与回测，后续再按实验目录留档；规划见 `README.md`。
