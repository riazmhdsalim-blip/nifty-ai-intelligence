"""Automated paper trading for Judge decisions; never sends broker orders.

Entry fills are simulated at the option ask plus configured slippage. Exit fills are
simulated at the bid minus slippage. Positions and every state transition are saved
in the append-only SQLite event journal and reconstructed after process restarts.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from math import ceil, floor, isfinite
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from .event_store import EventStoreError, SQLiteEventStore
from .models import JudgeDecision, MarketSnapshot, Verdict
from .options import OptionChainSnapshot, OptionContract, OptionQuote, UpstoxOptionsClient
from .risk import (
    OptionSide,
    OrderProposal,
    RiskContext,
    RiskLimits,
    assess_order,
)
from .validation import validate_snapshot

INDIA_TZ = ZoneInfo("Asia/Kolkata")
PAPER_PORTFOLIO_ID = "paper-portfolio"


@dataclass(frozen=True)
class PaperSettings:
    enabled: bool = True
    expiry_selector: str = "current_week"
    lots_per_trade: int = 1
    max_quantity: int = 150
    max_premium_per_unit: float = 500.0
    max_order_value: float = 15000.0
    max_daily_loss: float = 15000.0
    max_open_positions: int = 1
    max_trades_per_day: int = 3
    min_delta_abs: float = 0.55
    max_delta_abs: float = 0.75
    min_open_interest: int = 10000
    min_volume: int = 1000
    min_top_level_quantity: int = 100
    max_spread_pct: float = 3.0
    stop_loss_pct: float = 20.0
    take_profit_pct: float = 35.0
    max_holding_minutes: int = 90
    slippage_bps: float = 10.0
    min_entry_confidence: int = 65
    quote_max_age_seconds: int = 15
    max_underlying_mismatch_pct: float = 0.20
    reentry_cooldown_minutes: int = 15
    management_interval_seconds: int = 5
    entry_window_start: time = time(9, 25)
    entry_window_end: time = time(15, 10)
    force_exit_time: time = time(15, 20)

    def __post_init__(self) -> None:
        if self.expiry_selector not in {
            "current_week", "next_week", "far_week",
            "current_month", "next_month", "far_month",
        }:
            raise ValueError("unsupported paper expiry selector")
        if self.lots_per_trade < 1 or self.max_quantity < 1 or self.max_open_positions != 1:
            raise ValueError("paper mode currently supports one open position and positive lot/quantity limits")
        if self.max_trades_per_day < 1 or self.max_holding_minutes < 1:
            raise ValueError("paper trade/day and holding limits must be positive")
        monetary = (self.max_premium_per_unit, self.max_order_value, self.max_daily_loss)
        if not all(isfinite(x) and x > 0 for x in monetary):
            raise ValueError("paper monetary limits must be finite and positive")
        if not 0 < self.min_delta_abs < self.max_delta_abs <= 1:
            raise ValueError("paper delta range is invalid")
        if self.min_open_interest < 0 or self.min_volume < 0 or self.min_top_level_quantity < 0:
            raise ValueError("paper liquidity limits cannot be negative")
        if self.quote_max_age_seconds <= 0 or self.management_interval_seconds <= 0:
            raise ValueError("paper quote age and management interval must be positive")
        if self.reentry_cooldown_minutes < 0:
            raise ValueError("paper re-entry cooldown cannot be negative")
        if not 0 < self.max_spread_pct <= 100:
            raise ValueError("max_spread_pct must be between 0 and 100")
        if not 0 < self.stop_loss_pct < 100 or self.take_profit_pct <= 0:
            raise ValueError("paper stop/target percentages are invalid")
        if not 0 <= self.slippage_bps <= 500:
            raise ValueError("slippage_bps must be between 0 and 500")
        if not 0 <= self.min_entry_confidence <= 100:
            raise ValueError("min_entry_confidence must be between 0 and 100")

    @classmethod
    def from_environment(cls) -> "PaperSettings":
        def boolean(name: str, default: bool) -> bool:
            raw = os.getenv(name)
            if raw is None:
                return default
            if raw.strip().lower() in {"1", "true", "yes", "on"}:
                return True
            if raw.strip().lower() in {"0", "false", "no", "off"}:
                return False
            raise ValueError(f"{name} must be true or false")

        def integer(name: str, default: int) -> int:
            return int(os.getenv(name, str(default)))

        def number(name: str, default: float) -> float:
            return float(os.getenv(name, str(default)))

        return cls(
            enabled=boolean("PAPER_TRADING_ENABLED", True),
            expiry_selector=os.getenv("PAPER_EXPIRY_SELECTOR", "current_week"),
            lots_per_trade=integer("PAPER_LOTS_PER_TRADE", 1),
            max_quantity=integer("PAPER_MAX_QUANTITY", 150),
            max_premium_per_unit=number("PAPER_MAX_PREMIUM", 500.0),
            max_order_value=number("PAPER_MAX_ORDER_VALUE", 15000.0),
            max_daily_loss=number("PAPER_MAX_DAILY_LOSS", 15000.0),
            max_open_positions=integer("PAPER_MAX_OPEN_POSITIONS", 1),
            max_trades_per_day=integer("PAPER_MAX_TRADES_PER_DAY", 3),
            min_delta_abs=number("PAPER_MIN_DELTA", 0.55),
            max_delta_abs=number("PAPER_MAX_DELTA", 0.75),
            min_open_interest=integer("PAPER_MIN_OI", 10000),
            min_volume=integer("PAPER_MIN_VOLUME", 1000),
            min_top_level_quantity=integer("PAPER_MIN_TOP_QTY", 100),
            max_spread_pct=number("PAPER_MAX_SPREAD_PCT", 3.0),
            stop_loss_pct=number("PAPER_STOP_LOSS_PCT", 20.0),
            take_profit_pct=number("PAPER_TARGET_PCT", 35.0),
            max_holding_minutes=integer("PAPER_MAX_HOLDING_MINUTES", 90),
            slippage_bps=number("PAPER_SLIPPAGE_BPS", 10.0),
            min_entry_confidence=integer("PAPER_MIN_CONFIDENCE", 65),
            quote_max_age_seconds=integer("PAPER_QUOTE_MAX_AGE_SECONDS", 15),
            max_underlying_mismatch_pct=number("PAPER_MAX_SPOT_MISMATCH_PCT", 0.20),
            reentry_cooldown_minutes=integer("PAPER_REENTRY_COOLDOWN_MINUTES", 15),
            management_interval_seconds=integer("PAPER_MANAGEMENT_INTERVAL_SECONDS", 5),
        )


@dataclass(frozen=True)
class PaperOutcome:
    action: str
    reason: str
    position_id: str | None = None
    instrument_key: str | None = None
    quantity: int | None = None
    price: float | None = None
    pnl: float | None = None


@dataclass(frozen=True)
class SelectedContract:
    contract: OptionContract
    quote: OptionQuote
    spread_pct: float


class PaperTradingEngine:
    """Event-sourced long-option paper simulator with restart-safe position state."""

    def __init__(
        self,
        store: SQLiteEventStore,
        options_client: UpstoxOptionsClient | None,
        *,
        settings: PaperSettings | None = None,
    ):
        self.store = store
        self.options = options_client
        self.settings = settings or PaperSettings.from_environment()
        self._last_management_at: datetime | None = None
        self._last_entry_attempt_at: datetime | None = None

    def _events(self):
        return self.store.read(PAPER_PORTFOLIO_ID)

    def _open_positions(self) -> dict[str, dict[str, Any]]:
        active: dict[str, dict[str, Any]] = {}
        for event in self._events():
            payload = event.payload
            position_id = payload.get("position_id")
            if not position_id:
                continue
            if event.event_type == "paper_position_opened":
                active[position_id] = dict(payload)
            elif event.event_type == "paper_position_marked" and position_id in active:
                active[position_id]["last_bid"] = payload.get("bid_price")
                active[position_id]["last_marked_at"] = payload.get("marked_at")
                active[position_id]["unrealised_pnl"] = payload.get("unrealised_pnl", 0.0)
            elif event.event_type == "paper_position_closed":
                active.pop(position_id, None)
        return active

    def _daily_closed_pnl(self, local_date: date) -> float:
        total = 0.0
        for event in self._events():
            if event.event_type == "paper_position_closed":
                if event.payload.get("local_date") == local_date.isoformat():
                    total += float(event.payload.get("realised_pnl", 0.0))
        return total

    def _kill_switch_active(self) -> bool:
        configured = os.getenv("PAPER_KILL_SWITCH", "false").strip().lower() in {"1", "true", "yes", "on"}
        events = [event for event in self._events() if event.event_type == "paper_kill_switch_set"]
        return configured or (bool(events) and bool(events[-1].payload.get("active")))

    def set_kill_switch(self, active: bool, *, source: str = "admin") -> None:
        if not isinstance(active, bool):
            raise ValueError("kill switch state must be boolean")
        self._append(
            "paper_kill_switch_set",
            {
                "active": active,
                "source": source,
                "changed_at": datetime.now(timezone.utc).isoformat(),
            },
        )

    def _daily_entries(self, local_date: date) -> list[dict[str, Any]]:
        return [
            event.payload for event in self._events()
            if event.event_type == "paper_position_opened"
            and event.payload.get("local_date") == local_date.isoformat()
        ]

    def _snapshot_already_processed(self, snapshot_id: str) -> bool:
        return any(
            event.event_type == "paper_signal_processed"
            and event.payload.get("snapshot_id") == snapshot_id
            for event in self._events()
        )

    def _append(self, event_type: str, payload: dict[str, Any], *, event_id: str | None = None):
        return self.store.append(
            event_type,
            PAPER_PORTFOLIO_ID,
            payload,
            event_id=event_id,
        )

    def _mark_processed(self, snapshot_id: str, verdict: str, reason: str) -> None:
        key = str(uuid5(NAMESPACE_URL, f"paper-signal:{snapshot_id}"))
        try:
            self._append(
                "paper_signal_processed",
                {
                    "snapshot_id": snapshot_id,
                    "verdict": verdict,
                    "reason": reason,
                    "processed_at": datetime.now(timezone.utc).isoformat(),
                },
                event_id=key,
            )
        except EventStoreError as exc:
            if "duplicate event_id" not in str(exc):
                raise

    def _reject(self, snapshot: MarketSnapshot, decision: JudgeDecision, reason: str) -> PaperOutcome:
        self._mark_processed(snapshot.snapshot_id, decision.verdict.value, reason)
        self._append(
            "paper_signal_rejected",
            {
                "snapshot_id": snapshot.snapshot_id,
                "verdict": decision.verdict.value,
                "reason": reason,
                "rejected_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return PaperOutcome("rejected", reason)

    def _select_contract(
        self,
        decision: JudgeDecision,
        contracts: tuple[OptionContract, ...],
        chain: OptionChainSnapshot,
        now: datetime,
    ) -> SelectedContract:
        expected_type = "CE" if decision.verdict == Verdict.BUY_CALL else "PE"
        candidates: list[SelectedContract] = []
        contract_by_key = {
            item.instrument_key: item
            for item in contracts
            if item.expiry == chain.expiry and item.option_type == expected_type
        }
        for key, quote in chain.quotes.items():
            contract = contract_by_key.get(key)
            if contract is None or quote.option_type != expected_type:
                continue
            quote_age = (now - quote.observed_at).total_seconds()
            if quote_age < -2 or quote_age > self.settings.quote_max_age_seconds:
                continue
            delta_abs = abs(quote.delta)
            if not self.settings.min_delta_abs <= delta_abs <= self.settings.max_delta_abs:
                continue
            if quote.volume < self.settings.min_volume or quote.open_interest < self.settings.min_open_interest:
                continue
            required_depth = max(self.settings.min_top_level_quantity, contract.lot_size * self.settings.lots_per_trade)
            if min(quote.bid_quantity, quote.ask_quantity) < required_depth:
                continue
            if quote.bid_price <= 0 or quote.ask_price < quote.bid_price:
                continue
            mid = (quote.bid_price + quote.ask_price) / 2
            spread_pct = (quote.ask_price - quote.bid_price) / mid * 100
            if spread_pct > self.settings.max_spread_pct:
                continue
            candidates.append(SelectedContract(contract, quote, spread_pct))
        if not candidates:
            raise ValueError("No option contract passed delta, displayed-depth, volume/OI, spread and quote-quality filters")
        candidates.sort(
            key=lambda item: (
                abs(abs(item.quote.delta) - 0.65),
                item.spread_pct,
                -item.quote.open_interest,
                -item.quote.volume,
                item.contract.strike_price,
            )
        )
        return candidates[0]

    def _risk_limits(self) -> RiskLimits:
        return RiskLimits(
            max_order_quantity=self.settings.max_quantity,
            max_premium_per_unit=self.settings.max_premium_per_unit,
            max_order_value=self.settings.max_order_value,
            max_daily_loss=self.settings.max_daily_loss,
            max_open_positions=self.settings.max_open_positions,
        )

    def _session_is_tradeable(self, now: datetime, exchange_status: str) -> bool:
        local = now.astimezone(INDIA_TZ)
        return (
            local.weekday() < 5
            and self.settings.entry_window_start <= local.time().replace(tzinfo=None) <= self.settings.entry_window_end
            and exchange_status == "NORMAL_OPEN"
        )

    def _fetch_contracts_and_chain(
        self,
        now: datetime,
    ) -> tuple[tuple[OptionContract, ...], OptionChainSnapshot]:
        if self.options is None:
            raise ValueError("Upstox option-data client is not configured")
        contracts = self.options.get_option_contracts(
            expiry_selector=self.settings.expiry_selector
        )
        future_expiries = sorted({
            item.expiry for item in contracts
            if item.expiry and date.fromisoformat(item.expiry) > now.astimezone(INDIA_TZ).date()
        })
        if not future_expiries and self.settings.expiry_selector != "next_week":
            contracts = self.options.get_option_contracts(expiry_selector="next_week")
            future_expiries = sorted({
                item.expiry for item in contracts
                if item.expiry and date.fromisoformat(item.expiry) > now.astimezone(INDIA_TZ).date()
            })
        if not future_expiries:
            raise ValueError("No unexpired NIFTY option contracts are available")
        expiry = future_expiries[0]
        same_expiry = tuple(item for item in contracts if item.expiry == expiry)
        chain = self.options.get_option_chain(expiry)
        return same_expiry, chain

    def _open_trade(
        self,
        snapshot: MarketSnapshot,
        decision: JudgeDecision,
        *,
        now: datetime,
        exchange_status: str,
    ) -> PaperOutcome:
        if decision.verdict == Verdict.WAIT:
            return PaperOutcome("idle", "Judge verdict is WAIT")
        if decision.snapshot_id != snapshot.snapshot_id:
            return self._reject(snapshot, decision, "Judge decision and market snapshot IDs do not match")
        if decision.confidence < self.settings.min_entry_confidence:
            return self._reject(snapshot, decision, "Judge rule-strength score is below paper-entry threshold")
        validation_errors = validate_snapshot(snapshot, now=now)
        if validation_errors:
            return self._reject(snapshot, decision, "Market snapshot invalid: " + "; ".join(validation_errors[:5]))
        if not self._session_is_tradeable(now, exchange_status):
            return self._reject(snapshot, decision, f"Exchange/session gate failed: {exchange_status}")
        local_date = now.astimezone(INDIA_TZ).date()
        entries = self._daily_entries(local_date)
        if len(entries) >= self.settings.max_trades_per_day:
            return self._reject(snapshot, decision, "Maximum paper trades per day reached")
        recent_activity = [
            datetime.fromisoformat(item["opened_at"]) for item in entries
        ] + [
            datetime.fromisoformat(event.payload["closed_at"])
            for event in self._events()
            if event.event_type == "paper_position_closed"
            and event.payload.get("local_date") == local_date.isoformat()
        ]
        if recent_activity:
            latest = max(recent_activity)
            if (now - latest).total_seconds() < self.settings.reentry_cooldown_minutes * 60:
                return self._reject(snapshot, decision, "Paper re-entry cooldown is active")

        contracts, chain = self._fetch_contracts_and_chain(now)
        chain_age = (now - chain.observed_at).total_seconds()
        if chain_age < -2 or chain_age > self.settings.quote_max_age_seconds:
            return self._reject(snapshot, decision, "Option-chain snapshot is stale")
        spot_mismatch = abs(chain.underlying_spot_price - snapshot.index_quote.last_price) / snapshot.index_quote.last_price * 100
        if spot_mismatch > self.settings.max_underlying_mismatch_pct:
            return self._reject(snapshot, decision, "Option-chain NIFTY spot does not agree with the Judge snapshot")
        if self.options is None or self.options.get_market_status("NSE") != "NORMAL_OPEN":
            return self._reject(snapshot, decision, "NSE market closed before simulated entry")
        try:
            selected = self._select_contract(decision, contracts, chain, now)
        except ValueError as exc:
            return self._reject(snapshot, decision, str(exc))
        contract = selected.contract
        quote = selected.quote
        quantity = contract.lot_size * self.settings.lots_per_trade
        if contract.freeze_quantity and quantity > contract.freeze_quantity:
            return self._reject(snapshot, decision, "Simulated quantity exceeds the contract freeze limit")
        raw_entry = quote.ask_price * (1 + self.settings.slippage_bps / 10000)
        entry_price = ceil(raw_entry / contract.tick_size) * contract.tick_size
        stop_price = entry_price * (1 - self.settings.stop_loss_pct / 100)
        target_price = entry_price * (1 + self.settings.take_profit_pct / 100)
        order_value = quantity * entry_price

        risk_decision_side = OptionSide.CALL if decision.verdict == Verdict.BUY_CALL else OptionSide.PUT
        proposal = OrderProposal(
            side=risk_decision_side,
            quantity=quantity,
            premium=entry_price,
            stop_loss_premium=stop_price,
            estimated_worst_case_loss=order_value,
        )
        closed_pnl = self._daily_closed_pnl(local_date)
        context = RiskContext(
            market_data_valid=True,
            broker_healthy=True,
            within_trading_session=True,
            kill_switch_active=self._kill_switch_active(),
            daily_realised_pnl=closed_pnl,
            daily_unrealised_pnl=0.0,
            open_positions=len(self._open_positions()),
        )
        risk = assess_order(decision, proposal, context, self._risk_limits())
        if not risk.approved:
            return self._reject(snapshot, decision, "Independent paper risk gate veto: " + "; ".join(risk.reasons))

        position_id = str(uuid4())
        payload = {
            "position_id": position_id,
            "snapshot_id": snapshot.snapshot_id,
            "judge_verdict": decision.verdict.value,
            "judge_confidence": decision.confidence,
            "opened_at": now.astimezone(timezone.utc).isoformat(),
            "local_date": local_date.isoformat(),
            "instrument_key": contract.instrument_key,
            "trading_symbol": contract.trading_symbol,
            "expiry": contract.expiry,
            "option_type": contract.option_type,
            "strike_price": contract.strike_price,
            "lot_size": contract.lot_size,
            "tick_size": contract.tick_size,
            "lots": self.settings.lots_per_trade,
            "quantity": quantity,
            "entry_ask": quote.ask_price,
            "entry_fill_price": entry_price,
            "entry_slippage_bps": self.settings.slippage_bps,
            "bid_at_entry": quote.bid_price,
            "ask_at_entry": quote.ask_price,
            "delta_at_entry": quote.delta,
            "iv_at_entry": quote.implied_volatility,
            "oi_at_entry": quote.open_interest,
            "volume_at_entry": quote.volume,
            "spread_pct_at_entry": selected.spread_pct,
            "stop_loss_price": stop_price,
            "target_price": target_price,
            "underlying_spot_at_entry": chain.underlying_spot_price,
            "maximum_loss_at_entry": order_value,
            "status": "OPEN",
            "mode": "PAPER_ONLY",
        }
        self._append("paper_position_opened", payload)
        self._mark_processed(snapshot.snapshot_id, decision.verdict.value, "Paper position opened")
        return PaperOutcome(
            "opened",
            f"Paper {contract.option_type} position opened; entry simulated at ask plus slippage",
            position_id,
            contract.instrument_key,
            quantity,
            entry_price,
        )

    def _manage_positions(self, now: datetime, exchange_status: str) -> tuple[PaperOutcome, ...]:
        positions = self._open_positions()
        if not positions:
            return ()
        if self._last_management_at and (
            now - self._last_management_at
        ).total_seconds() < self.settings.management_interval_seconds:
            return ()
        self._last_management_at = now
        outcomes: list[PaperOutcome] = []
        for position_id, position in positions.items():
            if exchange_status != "NORMAL_OPEN":
                local_now = now.astimezone(INDIA_TZ).time().replace(tzinfo=None)
                opened_at = datetime.fromisoformat(str(position["opened_at"]))
                age_minutes = (now - opened_at).total_seconds() / 60
                due = (
                    local_now >= self.settings.force_exit_time
                    or age_minutes >= self.settings.max_holding_minutes
                    or now.astimezone(INDIA_TZ).date() >= date.fromisoformat(str(position["expiry"]))
                )
                if due:
                    self._append(
                        "paper_exit_pending",
                        {
                            "position_id": position_id,
                            "at": now.astimezone(timezone.utc).isoformat(),
                            "reason": "Exit condition reached while NSE is not NORMAL_OPEN; waiting for a fresh market bid",
                            "exchange_status": exchange_status,
                        },
                    )
                continue
            if self.options is None:
                outcomes.append(PaperOutcome("monitor_error", "Upstox option-data client is unavailable"))
                continue
            try:
                chain = self.options.get_option_chain(str(position["expiry"]))
            except Exception as exc:
                self._append(
                    "paper_position_monitor_error",
                    {
                        "position_id": position_id,
                        "at": now.astimezone(timezone.utc).isoformat(),
                        "error_type": type(exc).__name__,
                    },
                )
                continue
            if self.options.get_market_status("NSE") != "NORMAL_OPEN":
                self._append(
                    "paper_exit_pending",
                    {
                        "position_id": position_id,
                        "at": now.astimezone(timezone.utc).isoformat(),
                        "reason": "NSE session closed during option quote retrieval; simulated exit deferred",
                    },
                )
                continue
            quote = chain.quotes.get(str(position["instrument_key"]))
            if quote is None:
                self._append(
                    "paper_exit_pending",
                    {
                        "position_id": position_id,
                        "at": now.astimezone(timezone.utc).isoformat(),
                        "reason": "Current two-sided option quote is unavailable",
                    },
                )
                continue
            quote_age = (now - quote.observed_at).total_seconds()
            if quote_age < -2 or quote_age > self.settings.quote_max_age_seconds:
                continue

            bid = quote.bid_price
            entry = float(position["entry_fill_price"])
            quantity = int(position["quantity"])
            unrealised = (bid - entry) * quantity
            self._append(
                "paper_position_marked",
                {
                    "position_id": position_id,
                    "marked_at": now.astimezone(timezone.utc).isoformat(),
                    "bid_price": bid,
                    "unrealised_pnl": unrealised,
                    "quote_age_seconds": quote_age,
                },
            )
            opened_at = datetime.fromisoformat(str(position["opened_at"]))
            age_minutes = (now - opened_at).total_seconds() / 60
            local_now = now.astimezone(INDIA_TZ).time().replace(tzinfo=None)
            exit_reason = None
            if bid <= float(position["stop_loss_price"]):
                exit_reason = "STOP_LOSS"
            elif bid >= float(position["target_price"]):
                exit_reason = "TARGET"
            elif age_minutes >= self.settings.max_holding_minutes:
                exit_reason = "MAX_HOLDING_TIME"
            elif local_now >= self.settings.force_exit_time:
                exit_reason = "SESSION_END"
            if not exit_reason:
                continue

            tick_size = float(position.get("tick_size", 0.05))
            exit_price = floor((bid * (1 - self.settings.slippage_bps / 10000)) / tick_size) * tick_size
            if exit_price <= 0:
                continue
            realised_pnl = (exit_price - entry) * quantity
            self._append(
                "paper_position_closed",
                {
                    "position_id": position_id,
                    "closed_at": now.astimezone(timezone.utc).isoformat(),
                    "local_date": now.astimezone(INDIA_TZ).date().isoformat(),
                    "exit_reason": exit_reason,
                    "exit_bid": bid,
                    "exit_fill_price": exit_price,
                    "exit_slippage_bps": self.settings.slippage_bps,
                    "quantity": quantity,
                    "entry_fill_price": entry,
                    "realised_pnl": round(realised_pnl, 2),
                    "realised_return_pct": (exit_price / entry - 1) * 100,
                    "status": "CLOSED",
                    "mode": "PAPER_ONLY",
                },
            )
            outcomes.append(
                PaperOutcome(
                    "closed",
                    f"Paper position closed: {exit_reason}",
                    position_id,
                    str(position["instrument_key"]),
                    quantity,
                    exit_price,
                    realised_pnl,
                )
            )
        return tuple(outcomes)

    def manage_open_positions(self, *, now: datetime | None = None) -> tuple[PaperOutcome, ...]:
        """Independently manage open positions without requiring a fresh NIFTY snapshot."""
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        positions = self._open_positions()
        if not positions:
            return ()
        if self.options is None:
            return (PaperOutcome("monitor_error", "Upstox option-data client is unavailable"),)
        try:
            exchange_status = self.options.get_market_status("NSE")
        except Exception as exc:
            self._append(
                "paper_market_status_error",
                {
                    "at": current.astimezone(timezone.utc).isoformat(),
                    "error_type": type(exc).__name__,
                },
            )
            return (PaperOutcome("monitor_error", "NSE market status is unavailable; position is left unchanged"),)
        return self._manage_positions(current, exchange_status)

    def process_snapshot(
        self,
        snapshot: MarketSnapshot,
        decision: JudgeDecision,
        *,
        now: datetime | None = None,
    ) -> tuple[PaperOutcome, ...]:
        """Manage existing positions, then optionally open one paper position."""
        if not self.settings.enabled:
            return (PaperOutcome("disabled", "Paper trading is disabled by configuration"),)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if self._open_positions():
            return (PaperOutcome("holding", "Open paper position is managed by the independent position monitor"),)

        if decision.verdict == Verdict.WAIT:
            return (PaperOutcome("idle", "Judge verdict is WAIT"),)
        if self._snapshot_already_processed(snapshot.snapshot_id):
            return (PaperOutcome("duplicate", "This snapshot has already been processed"),)
        if self._last_entry_attempt_at and (
            current - self._last_entry_attempt_at
        ).total_seconds() < 30:
            return (PaperOutcome("cooldown", "Transient option-data retry cooldown is active"),)

        self._last_entry_attempt_at = current
        try:
            if self.options is None:
                raise ValueError("Upstox option-data client is not configured")
            exchange_status = self.options.get_market_status("NSE")
            outcome = self._open_trade(
                snapshot,
                decision,
                now=current,
                exchange_status=exchange_status,
            )
            return (outcome,)
        except Exception as exc:
            self._mark_processed(snapshot.snapshot_id, decision.verdict.value, f"Paper entry error: {type(exc).__name__}")
            self._append(
                "paper_entry_error",
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "at": current.astimezone(timezone.utc).isoformat(),
                    "error_type": type(exc).__name__,
                },
            )
            return (PaperOutcome("error", f"Paper entry failed safely ({type(exc).__name__})"),)

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("history limit must be between 1 and 500")
        opened: dict[str, dict[str, Any]] = {}
        closed: dict[str, dict[str, Any]] = {}
        for event in self._events():
            position_id = event.payload.get("position_id")
            if not position_id:
                continue
            if event.event_type == "paper_position_opened":
                opened[position_id] = dict(event.payload)
            elif event.event_type == "paper_position_closed":
                closed[position_id] = dict(event.payload)
        rows = []
        for position_id, entry in opened.items():
            row = {"position_id": position_id, **entry}
            if position_id in closed:
                row.update({
                    "status": "CLOSED",
                    "closed_at": closed[position_id].get("closed_at"),
                    "exit_reason": closed[position_id].get("exit_reason"),
                    "exit_bid": closed[position_id].get("exit_bid"),
                    "exit_fill_price": closed[position_id].get("exit_fill_price"),
                    "realised_pnl": closed[position_id].get("realised_pnl"),
                    "realised_return_pct": closed[position_id].get("realised_return_pct"),
                })
            else:
                row["status"] = "OPEN"
                position = self._open_positions().get(position_id, {})
                row["last_bid"] = position.get("last_bid")
                row["unrealised_pnl"] = position.get("unrealised_pnl")
            rows.append(row)
        rows.sort(key=lambda item: str(item.get("opened_at", "")), reverse=True)
        return rows[:limit]

    def status(self) -> dict[str, Any]:
        events = self._events()
        open_positions = self._open_positions()
        today = datetime.now(INDIA_TZ).date()
        closed_today = [
            event.payload for event in events
            if event.event_type == "paper_position_closed"
            and event.payload.get("local_date") == today.isoformat()
        ]
        entries_today = self._daily_entries(today)
        return {
            "enabled": self.settings.enabled,
            "kill_switch_active": self._kill_switch_active(),
            "mode": "PAPER_ONLY",
            "open_positions": list(open_positions.values()),
            "open_position_count": len(open_positions),
            "entries_today": len(entries_today),
            "closed_trades_today": len(closed_today),
            "realised_pnl_today": round(sum(float(item.get("realised_pnl", 0.0)) for item in closed_today), 2),
            "unrealised_pnl": round(sum(float(item.get("unrealised_pnl", 0.0)) for item in open_positions.values()), 2),
            "trade_history": self.history(20),
            "orders_sent_to_broker": 0,
            "stop_loss": "internal quote-monitored paper exit",
            "take_profit": "internal quote-monitored paper exit",
        }
