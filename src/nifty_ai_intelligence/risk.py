"""Independent execution risk gate.

The Judge chooses direction; this module independently decides whether a proposed
long-option order is eligible for execution. It deliberately has no broker client.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite

from .models import JudgeDecision, Verdict


class OptionSide(str, Enum):
    CALL = "CALL"
    PUT = "PUT"


@dataclass(frozen=True)
class RiskLimits:
    max_order_quantity: int
    max_premium_per_unit: float
    max_order_value: float
    max_daily_loss: float
    max_open_positions: int

    def __post_init__(self) -> None:
        if self.max_order_quantity <= 0:
            raise ValueError("max_order_quantity must be positive")
        monetary_limits = (self.max_premium_per_unit, self.max_order_value, self.max_daily_loss)
        if not all(isfinite(value) and value > 0 for value in monetary_limits):
            raise ValueError("monetary risk limits must be finite and positive")
        if self.max_open_positions < 0:
            raise ValueError("max_open_positions cannot be negative")


@dataclass(frozen=True)
class OrderProposal:
    side: OptionSide
    quantity: int
    premium: float
    stop_loss_premium: float
    estimated_worst_case_loss: float


@dataclass(frozen=True)
class RiskContext:
    market_data_valid: bool
    broker_healthy: bool
    within_trading_session: bool
    kill_switch_active: bool
    daily_realised_pnl: float
    daily_unrealised_pnl: float
    open_positions: int


@dataclass(frozen=True)
class RiskAssessment:
    approved: bool
    reasons: tuple[str, ...]


def assess_order(
    decision: JudgeDecision,
    proposal: OrderProposal,
    context: RiskContext,
    limits: RiskLimits,
) -> RiskAssessment:
    """Fail-closed pre-trade permission check; approval is not broker confirmation."""
    reasons: list[str] = []

    if decision.verdict == Verdict.WAIT:
        reasons.append("Judge verdict is WAIT")
    elif decision.verdict == Verdict.BUY_CALL and proposal.side != OptionSide.CALL:
        reasons.append("Proposed option side does not match Judge BUY CALL verdict")
    elif decision.verdict == Verdict.BUY_PUT and proposal.side != OptionSide.PUT:
        reasons.append("Proposed option side does not match Judge BUY PUT verdict")

    if not context.market_data_valid:
        reasons.append("Market data is invalid or stale")
    if not context.broker_healthy:
        reasons.append("Broker connection or account state is unhealthy")
    if not context.within_trading_session:
        reasons.append("Outside configured trading session")
    if context.kill_switch_active:
        reasons.append("Emergency kill switch is active")
    if context.open_positions >= limits.max_open_positions:
        reasons.append("Maximum open-position limit reached")
    if context.open_positions < 0:
        reasons.append("Open-position count is invalid")

    if not isinstance(proposal.quantity, int) or isinstance(proposal.quantity, bool):
        reasons.append("Order quantity must be a whole number")
    elif proposal.quantity <= 0 or proposal.quantity > limits.max_order_quantity:
        reasons.append("Order quantity is outside configured limit")
    if not isfinite(proposal.premium) or proposal.premium <= 0 or proposal.premium > limits.max_premium_per_unit:
        reasons.append("Option premium is outside configured limit")
    order_value = proposal.quantity * proposal.premium
    if order_value > limits.max_order_value:
        reasons.append("Order value exceeds configured limit")
    if not isfinite(proposal.stop_loss_premium) or proposal.stop_loss_premium <= 0 or proposal.stop_loss_premium >= proposal.premium:
        reasons.append("A valid protective stop-loss premium is required")
    if not isfinite(proposal.estimated_worst_case_loss) or proposal.estimated_worst_case_loss <= 0:
        reasons.append("Estimated worst-case loss must be finite and positive")
    elif isfinite(order_value) and proposal.estimated_worst_case_loss < order_value:
        reasons.append("Estimated worst-case loss understates the full long-option premium at risk")

    # A long option can lose its full premium. Never trust a caller-supplied
    # estimate below premium × quantity when calculating remaining daily risk.
    worst_case_loss = max(
        order_value if isfinite(order_value) and order_value > 0 else 0.0,
        proposal.estimated_worst_case_loss if isfinite(proposal.estimated_worst_case_loss) else 0.0,
    )

    pnl_values = (context.daily_realised_pnl, context.daily_unrealised_pnl)
    if not all(isfinite(value) for value in pnl_values):
        reasons.append("Daily P&L state is invalid")
        daily_pnl = 0.0
    else:
        daily_pnl = sum(pnl_values)
        remaining_loss_budget = limits.max_daily_loss + daily_pnl
        if remaining_loss_budget <= 0:
            reasons.append("Daily loss limit has been reached")
        elif worst_case_loss > remaining_loss_budget:
            reasons.append("Proposed trade could breach the remaining daily loss budget")

    return RiskAssessment(approved=not reasons, reasons=tuple(reasons))
