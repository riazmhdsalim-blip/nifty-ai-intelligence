from nifty_ai_intelligence.models import JudgeDecision, Verdict
from nifty_ai_intelligence.risk import (
    OptionSide, OrderProposal, RiskContext, RiskLimits, assess_order,
)


LIMITS = RiskLimits(
    max_order_quantity=50,
    max_premium_per_unit=500,
    max_order_value=20_000,
    max_daily_loss=2_000,
    max_open_positions=1,
)
GOOD_CONTEXT = RiskContext(
    market_data_valid=True,
    broker_healthy=True,
    within_trading_session=True,
    kill_switch_active=False,
    daily_realised_pnl=0,
    daily_unrealised_pnl=0,
    open_positions=0,
)
GOOD_ORDER = OrderProposal(
    side=OptionSide.CALL,
    quantity=10,
    premium=100,
    stop_loss_premium=80,
    estimated_worst_case_loss=1_000,
)


def test_risk_gate_approves_valid_order_matching_judge():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    result = assess_order(decision, GOOD_ORDER, GOOD_CONTEXT, LIMITS)
    assert result.approved is True
    assert result.reasons == ()


def test_wait_verdict_never_passes_risk_gate():
    decision = JudgeDecision(Verdict.WAIT, "snapshot-1", "no edge")
    result = assess_order(decision, GOOD_ORDER, GOOD_CONTEXT, LIMITS)
    assert result.approved is False
    assert "Judge verdict is WAIT" in result.reasons


def test_option_side_must_match_judge():
    decision = JudgeDecision(Verdict.BUY_PUT, "snapshot-1", "bear case passed")
    result = assess_order(decision, GOOD_ORDER, GOOD_CONTEXT, LIMITS)
    assert result.approved is False
    assert any("does not match" in reason for reason in result.reasons)


def test_risk_engine_vetoes_stale_data_broker_failure_and_kill_switch():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    context = RiskContext(False, False, True, True, 0, 0, 0)
    result = assess_order(decision, GOOD_ORDER, context, LIMITS)
    assert result.approved is False
    assert len(result.reasons) >= 3


def test_daily_loss_and_position_limit_veto():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    context = RiskContext(True, True, True, False, -1500, -600, 1)
    result = assess_order(decision, GOOD_ORDER, context, LIMITS)
    assert result.approved is False
    assert any("Daily loss limit" in reason for reason in result.reasons)
    assert any("Maximum open-position" in reason for reason in result.reasons)


def test_invalid_stop_and_oversized_order_are_rejected():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    order = OrderProposal(OptionSide.CALL, 100, 600, 700, 2500)
    result = assess_order(decision, order, GOOD_CONTEXT, LIMITS)
    assert result.approved is False
    assert len(result.reasons) >= 4


def test_limits_reject_nonpositive_configuration():
    import pytest
    with pytest.raises(ValueError):
        RiskLimits(0, 500, 20_000, 2_000, 1)


def test_trade_must_fit_remaining_daily_loss_budget():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    context = RiskContext(True, True, True, False, -1600, 0, 0)
    result = assess_order(decision, GOOD_ORDER, context, LIMITS)
    assert result.approved is False
    assert any("remaining daily loss budget" in reason for reason in result.reasons)


def test_non_finite_market_or_order_values_fail_closed():
    from math import nan
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    context = RiskContext(True, True, True, False, nan, 0, 0)
    result = assess_order(decision, GOOD_ORDER, context, LIMITS)
    assert result.approved is False
    assert any("P&L state is invalid" in reason for reason in result.reasons)


def test_caller_cannot_understate_long_option_max_loss():
    decision = JudgeDecision(Verdict.BUY_CALL, "snapshot-1", "bull case passed")
    understated = OrderProposal(OptionSide.CALL, 10, 100, 80, 100)
    result = assess_order(decision, understated, GOOD_CONTEXT, LIMITS)
    assert result.approved is False
    assert any("understates the full long-option premium" in reason for reason in result.reasons)
