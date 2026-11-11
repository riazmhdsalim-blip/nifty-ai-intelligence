"""Deterministic Judge safety gates. No broker execution is implemented."""
from .models import AgentReport, Direction, JudgeDecision, MarketSnapshot, Verdict
from .validation import validate_snapshot

def judge_reports(snapshot: MarketSnapshot, bull: AgentReport, bear: AgentReport,
                  *, now=None, minimum_confidence: int = 65) -> JudgeDecision:
    errors = list(validate_snapshot(snapshot, now=now))
    if bull.snapshot_id != snapshot.snapshot_id:
        errors.append("Bull report does not match the shared snapshot")
    if bear.snapshot_id != snapshot.snapshot_id:
        errors.append("Bear report does not match the shared snapshot")
    if bull.agent_name.lower() != "bull":
        errors.append("Bull report has an invalid agent identity")
    if bear.agent_name.lower() != "bear":
        errors.append("Bear report has an invalid agent identity")
    if errors:
        return JudgeDecision(Verdict.WAIT, snapshot.snapshot_id,
            "Mandatory data or report validation failed: " + "; ".join(errors),
            bull.evidence, bear.evidence, 0)
    if bull.direction == Direction.BULLISH and bear.direction == Direction.BEARISH:
        return JudgeDecision(Verdict.WAIT, snapshot.snapshot_id,
            "Bull and Bear reports conflict; further confirmation is required.",
            bull.evidence, bear.evidence, min(bull.confidence, bear.confidence))
    if bull.direction == Direction.BULLISH and bull.confidence >= minimum_confidence:
        return JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id,
            "Bull case passed the initial confidence gate. Option-specific checks are still required.",
            bull.evidence, bull.contradictions + bear.evidence, bull.confidence)
    if bear.direction == Direction.BEARISH and bear.confidence >= minimum_confidence:
        return JudgeDecision(Verdict.BUY_PUT, snapshot.snapshot_id,
            "Bear case passed the initial confidence gate. Option-specific checks are still required.",
            bear.evidence, bear.contradictions + bull.evidence, bear.confidence)
    return JudgeDecision(Verdict.WAIT, snapshot.snapshot_id,
        "Neither side passed the initial confidence gate.",
        bull.evidence, bear.evidence, max(bull.confidence, bear.confidence))
