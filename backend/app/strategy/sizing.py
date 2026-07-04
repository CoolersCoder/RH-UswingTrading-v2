"""仓位计算 — 固定百分比风险规则 + ATR 止损。

移植自 RH-UswingTrader services/api/app/risk/position.py（原样）。
纯函数，无外部依赖，便于单元测试对拍。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PositionPlan:
    shares: int
    risk_per_share: float
    total_risk: float
    position_value: float
    risk_pct_of_account: float
    suggested_target: float | None
    reward_risk_ratio: float | None


def compute_position(
    account_size: float,
    entry: float,
    stop: float,
    risk_pct: float = 0.006,
    reward_risk: float = 2.0,
    buying_power: float | None = None,
    max_position_value: float | None = None,
) -> PositionPlan:
    """按固定百分比风险计算建仓股数。

    规则: 股数 = (账户 × risk_pct) / (entry - stop)，向下取整。
    buying_power 给定时再加一道上限（shares ≤ buying_power // entry），
    防止止损贴太近时市值远超账户、下单被券商 403 拒。
    max_position_value 给定时按市值上限裁剪股数 —— 与回测 portfolio 同口径
    (min(风险股数, 权重上限, 敞口余量)): 止损贴得近的候选降低仓位继续买,
    而不是留给风控闸整单拒绝。≤0 表示已无余量, 股数归零。
    """
    if account_size <= 0 or entry <= 0:
        raise ValueError("account_size 与 entry 必须为正")
    if stop <= 0 or stop >= entry:
        raise ValueError("做多场景下 stop 必须为正且小于 entry")
    if not (0 < risk_pct < 1):
        raise ValueError("risk_pct 应在 (0, 1) 区间")

    risk_per_share = entry - stop
    max_risk_dollars = account_size * risk_pct
    shares = int(max_risk_dollars // risk_per_share)
    if buying_power is not None and buying_power > 0:
        shares = min(shares, int(buying_power // entry))
    if max_position_value is not None:
        shares = min(shares, max(0, int(max_position_value // entry)))

    total_risk = shares * risk_per_share
    position_value = shares * entry
    risk_pct_actual = total_risk / account_size if account_size else 0.0

    suggested_target = None
    rr = None
    if reward_risk and reward_risk > 0:
        suggested_target = entry + reward_risk * risk_per_share
        rr = reward_risk

    return PositionPlan(
        shares=shares,
        risk_per_share=round(risk_per_share, 4),
        total_risk=round(total_risk, 2),
        position_value=round(position_value, 2),
        risk_pct_of_account=round(risk_pct_actual, 4),
        suggested_target=round(suggested_target, 2) if suggested_target is not None else None,
        reward_risk_ratio=rr,
    )
