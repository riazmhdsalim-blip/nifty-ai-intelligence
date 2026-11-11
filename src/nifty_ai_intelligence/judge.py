"""Deterministic Judge gates. No broker execution is implemented."""
from __future__ import annotations

from .models import AgentReport, Direction, JudgeDecision, MarketSnapshot, Verdict
from .validation import validate_snapshot


def judge_reports(
    snapshot: MarketSnapshot,
    bull: AgentReport,
    bear: AgentReport,
    *,
    now=None,
    minimum_confidence: int = 65,
) -> JudgeDecision:
    """Evaluate two independent reports from the same snapshot; fail closed on ambiguity."""
    errors = list(validate_snapshot(snapshot, now=now))
    if not isinstance(minimum_confidence, int) or not 0 <= minimum_confidence <= 100:
        errors.append("minimum_confidence must be an integer from 0 to 100")
    if bull.snapshot_id != snapshot.snapshot_id:
        errors.append("Bull report does not match the shared snapshot")
    if bear.snapshot_id != snapshot.snapshot_id:
        errors.append("Bear report does not match the shared snapshot")
    if bull.agent_name.strip().lower() != "bull":
        errors.append("Bull report has an invalid agent identity")
    if bear.agent_name.strip().lower() != "bear":
        errors.append("Bear report has an invalid agent identity")
    if bull.direction not in (Direction.BULLISH, Direction.NEUTRAL):
        errors.append("Bull agent returned a direction outside its permitted mandate")
    if bear.direction not in (Direction.BEARISH, Direction.NEUTRAL):
        errors.append("Bear agent returned a direction outside its permitted mandate")
    if not bull.evidence:
        errors.append("Bull report contains no evidence")
    if not bear.evidence:
        errors.append("Bear report contains no evidence")
    if not bull.invalidation.strip():
        errors.append("Bull report has no invalidation condition")
    if not bear.invalidation.strip():
        errors.append("Bear report has no invalidation condition")

    if errors:
        return JudgeDecision(
            Verdict.WAIT,
            snapshot.snapshot_id,
            "Mandatory data or report validation failed: " + "; ".join(errors),
            bull.evidence,
            bear.evidence,
            0,
        )

    if bull.direction == Direction.BULLISH and bear.direction == Direction.BEARISH:
        return JudgeDecision(
            Verdict.WAIT,
            snapshot.snapshot_id,
            "Bull and Bear cases both qualified; unresolved directional conflict forces WAIT.",
            bull.evidence,
            bear.evidence,
            min(bull.confidence, bear.confidence),
        )

    if bull.direction == Direction.BULLISH:
        if bull.confidence >= minimum_confidence:
            return JudgeDecision(
                Verdict.BUY_CALL,
                snapshot.snapshot_id,
                "Bull case passed the initial rule-strength gate; option-specific suitability and independent risk checks remain mandatory.",
                bull.evidence,
                bull.contradictions + bear.evidence,
                bull.confidence,
            )
        return JudgeDecision(
            Verdict.WAIT,
            snapshot.snapshot_id,
            "Bull case did not pass the configured minimum rule-strength gate.",
            bull.evidence,
            bull.contradictions + bear.evidence,
            bull.confidence,
        )

    if bear.direction == Direction.BEARISH:
        if bear.confidence >= minimum_confidence:
            return JudgeDecision(
                Verdict.BUY_PUT,
                snapshot.snapshot_id,
                "Bear case passed the initial rule-strength gate; option-specific suitability and independent risk checks remain mandatory.",
                bear.evidence,
                bear.contradictions + bull.evidence,
                bear.confidence,
            )
        return JudgeDecision(
            Verdict.WAIT,
            snapshot.snapshot_id,
            "Bear case did not pass the configured minimum rule-strength gate.",
            bear.evidence,
            bear.contradictions + bull.evidence,
            bear.confidence,
        )

    if any("No completed aligned 15-minute candle set" in item for item in bull.evidence + bear.evidence):
        wait_reason = "No completed aligned 15-minute candle set is available; mandatory intraday confirmation forces WAIT."
    else:
        wait_reason = "Neither independent agent found sufficient directional evidence."

    return JudgeDecision(
        Verdict.WAIT,
        snapshot.snapshot_id,
        wait_reason,
        bull.evidence,
        bear.evidence,
        max(bull.confidence, bear.confidence),
    )
