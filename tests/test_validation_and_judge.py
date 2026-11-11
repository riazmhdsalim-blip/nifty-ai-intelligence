from datetime import datetime, timedelta, timezone
from nifty_ai_intelligence.judge import judge_reports
from nifty_ai_intelligence.models import AgentReport, Direction, InstrumentQuote, MarketSnapshot, Verdict
from nifty_ai_intelligence.validation import validate_snapshot

def make_snapshot(age_seconds=0, count=50, complete=True):
    now = datetime.now(timezone.utc)
    ts = now - timedelta(seconds=age_seconds)
    quotes = tuple(InstrumentQuote(f"NSE_EQ|TEST{i}", 100.0, 99.0, 1000, ts) for i in range(count))
    index = InstrumentQuote("NSE_INDEX|Nifty 50", 24000.0, 23900.0, 100000, ts)
    return MarketSnapshot("snapshot-test-001", ts, "NIFTY 50", index, quotes, 14.0, complete)

def report(name, direction, snapshot_id="snapshot-test-001", confidence=80):
    return AgentReport(name, snapshot_id, direction, ("test evidence",), (), confidence, "test invalidation")

def test_complete_fresh_snapshot_passes():
    assert validate_snapshot(make_snapshot()) == ()

def test_partial_constituents_fail_validation():
    assert any("expected 50" in e for e in validate_snapshot(make_snapshot(count=49)))

def test_stale_snapshot_fails_validation():
    assert any("stale" in e for e in validate_snapshot(make_snapshot(age_seconds=30)))

def test_incomplete_snapshot_forces_wait():
    s = make_snapshot(complete=False)
    assert judge_reports(s, report("Bull", Direction.BULLISH), report("Bear", Direction.NEUTRAL)).verdict == Verdict.WAIT

def test_conflicting_reports_force_wait():
    s = make_snapshot()
    assert judge_reports(s, report("Bull", Direction.BULLISH), report("Bear", Direction.BEARISH)).verdict == Verdict.WAIT

def test_mismatched_snapshot_forces_wait():
    s = make_snapshot()
    assert judge_reports(s, report("Bull", Direction.BULLISH), report("Bear", Direction.NEUTRAL, "wrong-id")).verdict == Verdict.WAIT


def test_future_dated_quote_fails_validation():
    snapshot = make_snapshot()
    future = datetime.now(timezone.utc) + timedelta(seconds=10)
    quotes = tuple(InstrumentQuote(q.instrument_key, q.last_price, q.previous_close, q.volume, future) for q in snapshot.constituent_quotes)
    altered = MarketSnapshot(snapshot.snapshot_id, snapshot.created_at, snapshot.market, snapshot.index_quote, quotes, snapshot.india_vix, snapshot.required_data_complete)
    assert any("unexpectedly in the future" in e for e in validate_snapshot(altered))


def test_bull_agent_cannot_submit_bearish_direction():
    s = make_snapshot()
    invalid_bull = report("Bull", Direction.BEARISH)
    decision = judge_reports(s, invalid_bull, report("Bear", Direction.NEUTRAL))
    assert decision.verdict == Verdict.WAIT
    assert "outside its permitted mandate" in decision.reason


def test_bear_agent_cannot_submit_bullish_direction():
    s = make_snapshot()
    invalid_bear = report("Bear", Direction.BULLISH)
    decision = judge_reports(s, report("Bull", Direction.NEUTRAL), invalid_bear)
    assert decision.verdict == Verdict.WAIT
    assert "outside its permitted mandate" in decision.reason


def test_agents_require_non_empty_evidence_and_invalidation():
    s = make_snapshot()
    invalid_bull = AgentReport("Bull", s.snapshot_id, Direction.BULLISH, (), (), 90, "")
    decision = judge_reports(s, invalid_bull, report("Bear", Direction.NEUTRAL))
    assert decision.verdict == Verdict.WAIT
    assert "no evidence" in decision.reason
    assert "no invalidation" in decision.reason
