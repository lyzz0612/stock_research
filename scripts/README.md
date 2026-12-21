# scripts

放需要持久化的脚本：数据抓取/校验、选股、策略、回测、模拟盘等。

- 从仓库根目录用项目 venv 运行：`.\.venv\Scripts\python.exe scripts\<name>.py`
- 取数优先读 `data/` 缓存
- 通用数据访问方式见 `../.agents/skills/stock-data/SKILL.md`
