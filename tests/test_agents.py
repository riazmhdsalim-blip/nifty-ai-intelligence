from datetime import datetime, timedelta, timezone

import pytest

from nifty_ai_intelligence.agents import AgentConfig, run_bear_agent, run_bull_agent
from nifty_ai_intelligence.decision_pipeline import evaluate_snapshot
from nifty_ai_intelligence.models import Direction, InstrumentQuote, MarketSnapshot, Verdict
from nifty_ai_intelligence.constituent_analysis import FifteenMinuteAnalysis


NOW = datetime(2026, 11, 11, 5, 0, tzinfo=timezone.utc)


def make_snapshot(index_pct: float, stock_pcts: list[float], *, complete=True, age=0, previous_close=True):
    assert len(stock_pcts) == 50
    timestamp = NOW - timedelta(seconds=age)
    index_prev = 24000.0 if previous_close else None
    index = InstrumentQuote(
        "NSE_INDEX|Nifty 50",
        24000.0 * (1 + index_pct / 100),
        index_prev,
        100000,
        timestamp,
    )
    constituents = tuple(
        InstrumentQuote(
            f"NSE_EQ|STOCK{i:02d}",
            100.0 * (1 + pct / 100),
            100.0 if previous_close else None,
            1000,
            timestamp,
        )
        for i, pct in enumerate(stock_pcts)
    )
    return MarketSnapshot(
        "agent-test-snapshot",
        timestamp,
        "NIFTY 50",
        index,
        constituents,
        14.0,
        complete,
    )


def test_bull_agent_builds_bull_case_with_opposing_evidence():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    report = run_bull_agent(snapshot, now=NOW)
    assert report.direction == Direction.BULLISH
    assert report.snapshot_id == snapshot.snapshot_id
    assert report.confidence >= 65
    assert report.evidence
    assert report.contradictions
    assert report.invalidation


def test_bear_agent_builds_bear_case_with_opposing_evidence():
    snapshot = make_snapshot(-0.30, [-0.20] * 40 + [0.10] * 10)
    report = run_bear_agent(snapshot, now=NOW)
    assert report.direction == Direction.BEARISH
    assert report.snapshot_id == snapshot.snapshot_id
    assert report.confidence >= 65
    assert report.evidence
    assert report.contradictions


def test_agents_receive_same_snapshot_and_judge_returns_buy_call():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.bull_report.snapshot_id == result.bear_report.snapshot_id == result.snapshot_id
    assert result.judge_decision.verdict == Verdict.BUY_CALL
    assert result.judge_decision.snapshot_id == snapshot.snapshot_id


def test_judge_returns_buy_put_for_qualified_bear_case():
    snapshot = make_snapshot(-0.30, [-0.20] * 40 + [0.10] * 10)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.judge_decision.verdict == Verdict.BUY_PUT


def test_balanced_snapshot_forces_wait():
    snapshot = make_snapshot(0.01, [0.02] * 25 + [-0.02] * 25)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.judge_decision.verdict == Verdict.WAIT


def test_missing_previous_close_forces_wait():
    snapshot = make_snapshot(0.30, [0.20] * 50, previous_close=False)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.bull_report.direction == Direction.NEUTRAL
    assert result.bear_report.direction == Direction.NEUTRAL
    assert result.judge_decision.verdict == Verdict.WAIT


def test_stale_snapshot_forces_both_agents_to_neutral_and_judge_wait():
    snapshot = make_snapshot(0.30, [0.20] * 50, age=20)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.bull_report.direction == Direction.NEUTRAL
    assert result.bear_report.direction == Direction.NEUTRAL
    assert result.judge_decision.verdict == Verdict.WAIT


def test_incomplete_snapshot_forces_wait():
    snapshot = make_snapshot(0.30, [0.20] * 50, complete=False)
    result = evaluate_snapshot(snapshot, now=NOW)
    assert result.judge_decision.verdict == Verdict.WAIT


def test_rule_strength_score_is_not_described_as_probability():
    snapshot = make_snapshot(0.30, [0.20] * 50)
    result = evaluate_snapshot(snapshot, now=NOW)
    from nifty_ai_intelligence.decision_pipeline import report_to_payload
    payload = report_to_payload(result.bull_report)
    assert payload["confidence_type"] == "uncalibrated_rule_strength_not_probability"


def test_config_rejects_unreasonable_breadth_threshold():
    with pytest.raises(ValueError):
        AgentConfig(min_breadth_fraction=0.5)


def _fifteen_minute_analysis(
    index_change=0.20,
    advancing=40,
    declining=10,
    average_change=0.10,
    *,
    timestamp=None,
):
    return FifteenMinuteAnalysis(
        timestamp=timestamp or NOW - timedelta(minutes=15),
        index_open=24000.0,
        index_close=24000.0 * (1 + index_change / 100),
        index_change_pct=index_change,
        advancing=advancing,
        declining=declining,
        unchanged=50 - advancing - declining,
        equal_weight_average_change_pct=average_change,
        strongest=(),
        weakest=(),
    )


def test_live_agent_config_requires_aligned_15_minute_confirmation():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    result = evaluate_snapshot(
        snapshot,
        now=NOW,
        config=AgentConfig(require_15m_confirmation=True),
    )
    assert result.judge_decision.verdict == Verdict.WAIT
    assert "15-minute" in result.judge_decision.reason


def test_daily_bull_case_is_rejected_when_15_minute_bar_is_bearish():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    bar = _fifteen_minute_analysis(-0.20, advancing=8, declining=42, average_change=-0.10)
    result = evaluate_snapshot(
        snapshot,
        now=NOW,
        config=AgentConfig(require_15m_confirmation=True),
        fifteen_minute_analysis=bar,
    )
    assert result.judge_decision.verdict == Verdict.WAIT
    assert result.bull_report.direction == Direction.NEUTRAL


def test_bull_case_requires_daily_and_15_minute_alignment():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    bar = _fifteen_minute_analysis()
    result = evaluate_snapshot(
        snapshot,
        now=NOW,
        config=AgentConfig(require_15m_confirmation=True),
        fifteen_minute_analysis=bar,
    )
    assert result.judge_decision.verdict == Verdict.BUY_CALL
    assert any("Completed 15-minute" in line for line in result.bull_report.evidence)


def test_stale_15_minute_confirmation_forces_wait():
    snapshot = make_snapshot(0.30, [0.20] * 40 + [-0.10] * 10)
    bar = _fifteen_minute_analysis(timestamp=NOW - timedelta(minutes=40))
    result = evaluate_snapshot(
        snapshot,
        now=NOW,
        config=AgentConfig(require_15m_confirmation=True),
        fifteen_minute_analysis=bar,
    )
    assert result.judge_decision.verdict == Verdict.WAIT
    assert result.bull_report.direction == Direction.NEUTRAL
