# -*- coding: utf-8 -*-
"""A 股 T+0 往返费用模型（统一口径，所有实验共用）。

一次完整 T0（正T：买 + 卖；反T：卖 + 买）都是「成交两次、卖出一次」，成本构成：

| 项目 | 费率 | 收取方向 | 说明 |
|---|---|---|---|
| 佣金 | 万 3（0.03%） | 买、卖各一次 | 券商默认档；已含经手费万 0.341 + 证管费万 0.2（若券商另收，需上调 rate） |
| 最低佣金 | 5 元/笔 | 买、卖各一次 | 单笔成交额 < 1.67 万时按 5 元收，小仓位实际费率更高 |
| 印花税 | 0.05% | 仅卖出 | 2023-08-28 起减半，单边 |
| 过户费 | 万 0.1（0.001%） | 买、卖各一次 | 2022-04-29 起沪深均按成交额收取 |
| 滑点 | 可选 | 买、卖各一次 | 本仓库回测默认「触及即成交」，实盘需另加；限价单约 0.01%~0.03%/边 |

基准往返成本（单笔 5 万元、不计滑点）：
    佣金 0.03%×2 + 印花税 0.05% + 过户费 0.001%×2 = **0.112%**

单笔 1 万元（触发 5 元最低佣金）：
    佣金 0.10% + 印花税 0.05% + 过户费 0.002% = **0.152%**

用法：
    import fees
    fees.COST_BASE          # 0.112（单笔 >=1.67 万，不计滑点）
    fees.COST_SMALL         # 0.152（单笔 1 万，触发最低佣金）
    fees.COST_BASE_SLIP    # 0.152（单笔 5 万 + 双边 0.02% 滑点）
    fees.round_trip_cost_pct(notional=30000, slippage_per_side=0.0001)
"""
from __future__ import annotations

COMMISSION_RATE = 0.0003      # 佣金万 3（含经手费/证管费的常见打包价）
MIN_COMMISSION = 5.0          # 单笔最低佣金（元）
STAMP_TAX = 0.0005            # 印花税，仅卖出
TRANSFER_FEE = 0.00001        # 过户费，买卖双向
DEFAULT_NOTIONAL = 50000.0    # 单笔动用的默认金额（元），用于判断是否触发最低佣金


def round_trip_cost_pct(notional: float = DEFAULT_NOTIONAL, commission_rate: float = COMMISSION_RATE,
                        min_commission: float = MIN_COMMISSION, stamp_tax: float = STAMP_TAX,
                        transfer_fee: float = TRANSFER_FEE, slippage_per_side: float = 0.0) -> float:
    """一次 T0 往返的总成本（% 成交额）：两次佣金 + 一次印花税 + 两次过户费 + 两次滑点。"""
    if notional <= 0:
        raise ValueError("notional 必须为正数")
    commission = max(notional * commission_rate, min_commission)   # 买、卖各一次
    cost = 2 * commission + notional * stamp_tax + 2 * notional * transfer_fee + 2 * notional * slippage_per_side
    return round(cost / notional * 100, 4)


def breakdown(notional: float = DEFAULT_NOTIONAL, slippage_per_side: float = 0.0) -> dict:
    """返回分项成本（%，相对成交额），便于报告里列明细。"""
    commission = max(notional * COMMISSION_RATE, MIN_COMMISSION)
    return {
        "notional": notional,
        "commission_pct": round(2 * commission / notional * 100, 4),
        "stamp_tax_pct": round(STAMP_TAX * 100, 4),
        "transfer_fee_pct": round(2 * TRANSFER_FEE * 100, 4),
        "slippage_pct": round(2 * slippage_per_side * 100, 4),
        "total_pct": round_trip_cost_pct(notional, slippage_per_side=slippage_per_side),
    }


COST_BASE = round_trip_cost_pct(DEFAULT_NOTIONAL)                        # 0.112
COST_SMALL = round_trip_cost_pct(10000.0)                                # 0.152（最低佣金）
COST_BASE_SLIP = round_trip_cost_pct(DEFAULT_NOTIONAL, slippage_per_side=0.0002)   # 0.152（+双边 0.02% 滑点）
COST_STRESS = round_trip_cost_pct(DEFAULT_NOTIONAL, commission_rate=0.0005,
                                  slippage_per_side=0.0003)              # 万5 佣金 + 0.03%/边 滑点


if __name__ == "__main__":
    for n, slip in ((50000, 0.0), (10000, 0.0), (30000, 0.0), (50000, 0.0002), (50000, 0.0003)):
        print(f"单笔 {n:>6.0f} 元、滑点 {slip * 100:.2f}%/边 -> 往返 {breakdown(n, slip)}")
    print(f"\nCOST_BASE={COST_BASE}  COST_SMALL={COST_SMALL}  COST_BASE_SLIP={COST_BASE_SLIP}  "
          f"COST_STRESS={COST_STRESS}")
