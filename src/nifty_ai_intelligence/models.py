"""Typed data contracts shared by ingestion, agents, and Judge."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

class Verdict(str, Enum):
    BUY_CALL = "BUY CALL"
    BUY_PUT = "BUY PUT"
    WAIT = "WAIT"

class Direction(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"

@dataclass(frozen=True)
class InstrumentQuote:
    instrument_key: str
    last_price: float
    previous_close: Optional[float]
    volume: Optional[int]
    observed_at: datetime

    def __post_init__(self):
        if not self.instrument_key.strip():
            raise ValueError("instrument_key is required")
        if self.last_price <= 0:
            raise ValueError("last_price must be positive")
        if self.volume is not None and self.volume < 0:
            raise ValueError("volume cannot be negative")

@dataclass(frozen=True)
class MarketSnapshot:
    snapshot_id: str
    created_at: datetime
    market: str
    index_quote: InstrumentQuote
    constituent_quotes: tuple[InstrumentQuote, ...]
    india_vix: Optional[float]
    required_data_complete: bool
    data_quality_notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        if not self.snapshot_id.strip():
            raise ValueError("snapshot_id is required")
        if self.market != "NIFTY 50":
            raise ValueError("market must be NIFTY 50")
        if self.india_vix is not None and self.india_vix <= 0:
            raise ValueError("india_vix must be positive when provided")

@dataclass(frozen=True)
class AgentReport:
    agent_name: str
    snapshot_id: str
    direction: Direction
    evidence: tuple[str, ...]
    contradictions: tuple[str, ...]
    confidence: int
    invalidation: str

    def __post_init__(self):
        if not 0 <= self.confidence <= 100:
            raise ValueError("confidence must be between 0 and 100")
        if not self.snapshot_id:
            raise ValueError("snapshot_id is required")

@dataclass(frozen=True)
class JudgeDecision:
    verdict: Verdict
    snapshot_id: str
    reason: str
    supporting_evidence: tuple[str, ...] = field(default_factory=tuple)
    opposing_evidence: tuple[str, ...] = field(default_factory=tuple)
    confidence: int = 0
