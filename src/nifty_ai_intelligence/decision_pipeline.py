"""Single-snapshot Bull -> Bear -> Judge orchestration.

The pipeline produces research verdicts only. It has no broker or execution capability.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .agents import AgentConfig, run_bear_agent, run_bull_agent
from .constituent_analysis import FifteenMinuteAnalysis
from .judge import judge_reports
from .models import AgentReport, JudgeDecision, MarketSnapshot


@dataclass(frozen=True)
class AgentPipelineResult:
    snapshot_id: str
    bull_report: AgentReport
    bear_report: AgentReport
    judge_decision: JudgeDecision


def evaluate_snapshot(
    snapshot: MarketSnapshot,
    *,
    now: datetime | None = None,
    config: AgentConfig = AgentConfig(),
    minimum_confidence: int = 65,
    fifteen_minute_analysis: FifteenMinuteAnalysis | None = None,
) -> AgentPipelineResult:
    """Run both independent agents on the exact same immutable snapshot, then Judge."""
    bull = run_bull_agent(snapshot, now=now, config=config, fifteen_minute_analysis=fifteen_minute_analysis)
    bear = run_bear_agent(snapshot, now=now, config=config, fifteen_minute_analysis=fifteen_minute_analysis)
    decision = judge_reports(
        snapshot,
        bull,
        bear,
        now=now,
        minimum_confidence=minimum_confidence,
    )
    return AgentPipelineResult(snapshot.snapshot_id, bull, bear, decision)


def report_to_payload(report: AgentReport) -> dict:
    return {
        "agent_name": report.agent_name,
        "snapshot_id": report.snapshot_id,
        "direction": report.direction.value,
        "evidence": list(report.evidence),
        "contradictions": list(report.contradictions),
        "confidence": report.confidence,
        "confidence_type": "uncalibrated_rule_strength_not_probability",
        "invalidation": report.invalidation,
    }


def decision_to_payload(decision: JudgeDecision) -> dict:
    return {
        "verdict": decision.verdict.value,
        "snapshot_id": decision.snapshot_id,
        "reason": decision.reason,
        "supporting_evidence": list(decision.supporting_evidence),
        "opposing_evidence": list(decision.opposing_evidence),
        "confidence": decision.confidence,
        "confidence_type": "uncalibrated_rule_strength_not_probability",
        "execution_authorized": False,
    }
