from datetime import datetime, timedelta, timezone
import subprocess
import sys
from zoneinfo import ZoneInfo

from nifty_ai_intelligence.event_store import SQLiteEventStore
from nifty_ai_intelligence.models import (
    InstrumentQuote,
    JudgeDecision,
    MarketSnapshot,
    Verdict,
)
from nifty_ai_intelligence.options import (
    OptionChainSnapshot,
    OptionContract,
    OptionQuote,
)
from nifty_ai_intelligence.paper_trading import PaperSettings, PaperTradingEngine


NOW = datetime(2026, 11, 11, 4, 30, tzinfo=timezone.utc)
EXPIRY = "2026-11-26"


def make_snapshot(snapshot_id="paper-snapshot", now=NOW):
    index = InstrumentQuote("NSE_INDEX|Nifty 50", 24000, 23900, 100000, now)
    stocks = tuple(
        InstrumentQuote(f"NSE_EQ|STOCK{i:02d}", 101, 100, 10000, now)
        for i in range(50)
    )
    return MarketSnapshot(
        snapshot_id=snapshot_id,
        created_at=now,
        market="NIFTY 50",
        index_quote=index,
        constituent_quotes=stocks,
        india_vix=14.0,
        required_data_complete=True,
    )


def make_quote(key, delta, now, bid=100.0, ask=100.05):
    return OptionQuote(
        instrument_key=key,
        expiry=EXPIRY,
        strike_price=24000,
        option_type="CE" if delta > 0 else "PE",
        underlying_spot_price=24000,
        ltp=(bid + ask) / 2,
        bid_price=bid,
        ask_price=ask,
        bid_quantity=500,
        ask_quantity=500,
        volume=10000,
        open_interest=25000,
        delta=delta,
        gamma=0.001,
        theta=-10,
        vega=5,
        implied_volatility=15,
        observed_at=now,
    )


def make_chain(now, *, call_bid=100.0, call_ask=100.05):
    return OptionChainSnapshot(
        expiry=EXPIRY,
        underlying_spot_price=24000,
        quotes={
            "NSE_FO|CALL": make_quote("NSE_FO|CALL", 0.65, now, call_bid, call_ask),
            "NSE_FO|PUT": make_quote("NSE_FO|PUT", -0.65, now, 100.0, 100.05),
        },
        observed_at=now,
    )


class FakeOptions:
    def __init__(self, now=NOW):
        self.now = now
        self.chain = make_chain(now)
        self.status = "NORMAL_OPEN"
        self.chain_calls = 0
        self.contracts = (
            OptionContract("NSE_FO|CALL", "NIFTY 24000 CE", EXPIRY, 24000, "CE", 25, 0.05, 1800),
            OptionContract("NSE_FO|PUT", "NIFTY 24000 PE", EXPIRY, 24000, "PE", 25, 0.05, 1800),
        )

    def get_market_status(self, exchange="NSE"):
        return self.status

    def get_option_contracts(self, underlying_key="NSE_INDEX|Nifty 50", expiry_selector="current_week"):
        return self.contracts

    def get_option_chain(self, expiry, underlying_key="NSE_INDEX|Nifty 50"):
        self.chain_calls += 1
        return self.chain


def settings(**overrides):
    values = {
        "enabled": True,
        "max_quantity": 150,
        "max_premium_per_unit": 500,
        "max_order_value": 15000,
        "max_daily_loss": 15000,
        "min_open_interest": 10000,
        "min_volume": 1000,
        "min_top_level_quantity": 100,
        "max_spread_pct": 3,
        "stop_loss_pct": 20,
        "take_profit_pct": 35,
        "slippage_bps": 10,
        "management_interval_seconds": 5,
    }
    values.update(overrides)
    return PaperSettings(**values)


def test_paper_engine_opens_one_lot_without_broker_orders_and_recovers(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)

    outcome = engine.process_snapshot(snapshot, decision, now=NOW)[0]

    assert outcome.action == "opened"
    assert outcome.quantity == 25
    status = engine.status()
    assert status["mode"] == "PAPER_ONLY"
    assert status["open_position_count"] == 1
    assert status["orders_sent_to_broker"] == 0
    recovered = PaperTradingEngine(SQLiteEventStore(tmp_path / "paper.sqlite3"), options, settings=settings())
    assert recovered.status()["open_position_count"] == 1


def test_paper_engine_uses_bid_for_exit_and_persists_realised_pnl(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    opened = engine.process_snapshot(snapshot, decision, now=NOW)[0]
    assert opened.action == "opened"

    later = NOW + timedelta(seconds=6)
    options.chain = make_chain(later, call_bid=140.0, call_ask=140.10)
    result = engine.manage_open_positions(now=later)[0]

    assert result.action == "closed"
    assert result.pnl is not None and result.pnl > 0
    status = engine.status()
    assert status["open_position_count"] == 0
    assert status["closed_trades_today"] == 1
    assert status["realised_pnl_today"] > 0
    assert engine.history()[0]["exit_reason"] == "TARGET"


def test_kill_switch_blocks_new_paper_entries_but_keeps_system_paper_only(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    engine.set_kill_switch(True)
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)

    result = engine.process_snapshot(snapshot, decision, now=NOW)[0]
    assert result.action == "rejected"
    assert "kill switch" in result.reason.lower()
    assert engine.status()["kill_switch_active"] is True
    assert engine.status()["orders_sent_to_broker"] == 0


def test_no_paper_entry_when_market_is_closed(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    options.status = "NORMAL_CLOSE"
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)

    result = engine.process_snapshot(snapshot, decision, now=NOW)[0]
    assert result.action == "rejected"
    assert "session gate" in result.reason.lower() or "market closed" in result.reason.lower()
    assert engine.status()["open_position_count"] == 0


def test_paper_engine_never_reuses_same_snapshot_after_entry_and_exit(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    engine.process_snapshot(snapshot, decision, now=NOW)

    later = NOW + timedelta(seconds=6)
    options.chain = make_chain(later, call_bid=140.0, call_ask=140.10)
    engine.manage_open_positions(now=later)
    result = engine.process_snapshot(snapshot, decision, now=later + timedelta(seconds=10))[0]
    assert result.action == "duplicate"
    assert engine.status()["entries_today"] == 1


def test_open_paper_position_is_not_closed_with_quotes_when_exchange_is_closed(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    assert engine.process_snapshot(snapshot, decision, now=NOW)[0].action == "opened"
    calls_before = options.chain_calls

    options.status = "NORMAL_CLOSE"
    later = NOW + timedelta(seconds=6)
    outcome = engine.process_snapshot(
        make_snapshot("closed-session-snapshot", later),
        JudgeDecision(Verdict.WAIT, "closed-session-snapshot", "Wait"),
        now=later,
    )[0]

    assert outcome.action == "holding"
    assert options.chain_calls == calls_before
    assert engine.status()["open_position_count"] == 1


def test_contract_that_fails_displayed_depth_filter_is_rejected(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    options.chain = OptionChainSnapshot(
        expiry=EXPIRY,
        underlying_spot_price=24000,
        quotes={
            "NSE_FO|CALL": make_quote("NSE_FO|CALL", 0.65, NOW, 100.0, 100.05).__class__(
                **{**make_quote("NSE_FO|CALL", 0.65, NOW).__dict__, "bid_quantity": 1, "ask_quantity": 1}
            ),
            "NSE_FO|PUT": make_quote("NSE_FO|PUT", -0.65, NOW),
        },
        observed_at=NOW,
    )
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)

    result = engine.process_snapshot(snapshot, decision, now=NOW)[0]
    assert result.action == "rejected"
    assert "depth" in result.reason.lower()
    assert engine.status()["open_position_count"] == 0


def test_open_paper_position_monitor_runs_without_a_new_valid_judge_signal(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    assert engine.process_snapshot(snapshot, decision, now=NOW)[0].action == "opened"

    later = NOW + timedelta(seconds=6)
    options.chain = make_chain(later, call_bid=140.0, call_ask=140.10)
    outcomes = engine.manage_open_positions(now=later)

    assert outcomes[0].action == "closed"
    assert engine.status()["open_position_count"] == 0


def test_judge_snapshot_processing_does_not_poll_or_manage_existing_position(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    assert engine.process_snapshot(snapshot, decision, now=NOW)[0].action == "opened"
    chain_calls = options.chain_calls

    later = NOW + timedelta(seconds=6)
    result = engine.process_snapshot(
        make_snapshot("new-hold-snapshot", later),
        JudgeDecision(Verdict.WAIT, "new-hold-snapshot", "Wait"),
        now=later,
    )[0]
    assert result.action == "holding"
    assert options.chain_calls == chain_calls


def test_open_position_is_managed_even_if_no_valid_market_snapshot_arrives(tmp_path):
    store = SQLiteEventStore(tmp_path / "paper.sqlite3")
    options = FakeOptions()
    engine = PaperTradingEngine(store, options, settings=settings())
    snapshot = make_snapshot()
    decision = JudgeDecision(Verdict.BUY_CALL, snapshot.snapshot_id, "Bull case accepted", confidence=90)
    assert engine.process_snapshot(snapshot, decision, now=NOW)[0].action == "opened"

    later = NOW + timedelta(seconds=6)
    options.chain = make_chain(later, call_bid=140.0, call_ask=140.10)

    # Position monitoring requires no MarketSnapshot or new Judge report.
    outcome = engine.manage_open_positions(now=later)[0]
    assert outcome.action == "closed"
    assert outcome.reason.endswith("TARGET")


def test_paper_state_recovers_after_writer_process_exits_abruptly(tmp_path):
    database = tmp_path / "paper-crash-recovery.sqlite3"
    local_date = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    script = """
import os
import sys
from datetime import datetime, timezone
from nifty_ai_intelligence.event_store import SQLiteEventStore

store = SQLiteEventStore(sys.argv[1])
store.append(
    "paper_position_opened",
    "paper-portfolio",
    {
        "position_id": "crash-recovery-position",
        "opened_at": datetime.now(timezone.utc).isoformat(),
        "local_date": sys.argv[2],
        "instrument_key": "NSE_FO|NIFTY-TEST",
        "quantity": 25,
        "entry_fill_price": 100.0,
        "status": "OPEN",
        "mode": "PAPER_ONLY",
    },
    event_id="crash-recovery-open",
)
store.append(
    "paper_kill_switch_set",
    "paper-portfolio",
    {"active": True, "source": "crash-recovery-test"},
    event_id="crash-recovery-kill-switch",
)
os._exit(0)
"""
    child = subprocess.run(
        [sys.executable, "-c", script, str(database), local_date],
        check=False,
        capture_output=True,
        text=True,
    )
    assert child.returncode == 0, child.stderr

    recovered = PaperTradingEngine(
        SQLiteEventStore(database), FakeOptions(), settings=settings()
    )
    status = recovered.status()
    assert status["open_position_count"] == 1
    assert status["open_positions"][0]["position_id"] == "crash-recovery-position"
    assert status["entries_today"] == 1
    assert status["kill_switch_active"] is True
    assert status["orders_sent_to_broker"] == 0


def test_sqlite_event_store_uses_full_synchronous_mode(tmp_path):
    store = SQLiteEventStore(tmp_path / "durability.sqlite3")
    with store._connect() as connection:
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2
