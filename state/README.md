# state

持久化状态数据（关注列表、模拟盘账户与成交记录等），暂用 CSV / JSON 文件，不引入数据库。

- `t0_focus_watchlist.csv`：T0 重点关注股票，`priority` 越小优先级越高（1 为最高），
  来源与定义见 `../docs/t0-focus-watchlist.md`。
