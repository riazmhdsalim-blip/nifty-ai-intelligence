"""Independent execution risk gate.

The Judge chooses direction; this module independently decides whether a proposed
long-option order is eligible for execution. It deliberately has no broker client.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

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
        if min(self.max_premium_per_unit, self.max_order_value, self.max_daily_loss) <= 0:
            raise ValueError("monetary risk limits must be positive")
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

    if proposal.quantity <= 0 or proposal.quantity > limits.max_order_quantity:
        reasons.append("Order quantity is outside configured limit")
    if proposal.premium <= 0 or proposal.premium > limits.max_premium_per_unit:
        reasons.append("Option premium is outside configured limit")
    order_value = proposal.quantity * proposal.premium
    if order_value > limits.max_order_value:
        reasons.append("Order value exceeds configured limit")
    if proposal.stop_loss_premium <= 0 or proposal.stop_loss_premium >= proposal.premium:
        reasons.append("A valid protective stop-loss premium is required")
    if proposal.estimated_worst_case_loss <= 0 or proposal.estimated_worst_case_loss > limits.max_daily_loss:
        reasons.append("Estimated worst-case loss exceeds configured risk limit")

    daily_pnl = context.daily_realised_pnl + context.daily_unrealised_pnl
    if daily_pnl <= -limits.max_daily_loss:
        reasons.append("Daily loss limit has been reached")

    return RiskAssessment(approved=not reasons, reasons=tuple(reasons))
