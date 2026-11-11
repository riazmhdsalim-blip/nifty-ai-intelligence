from datetime import datetime, timezone

from nifty_ai_intelligence.instruments import InstrumentSet
from nifty_ai_intelligence.live_snapshot import LiveFeedSnapshotBuilder
from nifty_ai_intelligence.validation import validate_snapshot
from nifty_ai_intelligence.websocket_feed import FeedEvent


NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)
STAMP_MS = int(NOW.timestamp() * 1000)


def instruments():
    return InstrumentSet(
        "NSE_INDEX|Nifty 50",
        "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|STOCK{i}" for i in range(50)),
        tuple(f"STOCK{i}" for i in range(50)),
    )


def feed_for(key):
    ltpc = {"ltp": 25000.0 if key == "NSE_INDEX|Nifty 50" else 15.0 if key == "NSE_INDEX|India VIX" else 100.0,
            "cp": 24900.0 if key == "NSE_INDEX|Nifty 50" else 14.5 if key == "NSE_INDEX|India VIX" else 99.0,
            "ltt": str(STAMP_MS)}
    if key.startswith("NSE_INDEX|"):
        return {"fullFeed": {"indexFF": {"ltpc": ltpc}}}
    return {"fullFeed": {"marketFF": {"ltpc": ltpc, "vtt": "123456"}}}


def event(keys):
    return FeedEvent(
        received_at=NOW,
        provider_timestamp_ms=STAMP_MS,
        message_type="live_feed",
        feeds={key: feed_for(key) for key in keys},
        market_info={},
    )


def test_live_feed_builder_creates_complete_immutable_snapshot():
    ins = instruments()
    builder = LiveFeedSnapshotBuilder(ins)
    builder.ingest(event(ins.all_quote_keys))
    snapshot = builder.build(now=NOW)
    assert snapshot.required_data_complete is True
    assert len(snapshot.constituent_quotes) == 50
    assert snapshot.index_quote.last_price == 25000
    assert snapshot.india_vix == 15
    assert snapshot.data_quality_notes == ()
    assert validate_snapshot(snapshot, now=NOW) == ()


def test_live_feed_builder_fails_closed_until_all_52_quotes_arrive():
    ins = instruments()
    builder = LiveFeedSnapshotBuilder(ins)
    builder.ingest(event(ins.all_quote_keys[:-1]))
    snapshot = builder.build(now=NOW)
    assert snapshot.required_data_complete is False
    assert any("Missing live feed quote" in note for note in snapshot.data_quality_notes)


def test_live_feed_builder_marks_old_quotes_stale():
    ins = instruments()
    builder = LiveFeedSnapshotBuilder(ins)
    builder.ingest(event(ins.all_quote_keys))
    snapshot = builder.build(now=NOW.replace(second=20))
    assert snapshot.required_data_complete is False
    assert any("Stale live feed quote" in note for note in snapshot.data_quality_notes)


def test_live_feed_builder_ignores_unrequested_instruments():
    ins = instruments()
    builder = LiveFeedSnapshotBuilder(ins)
    builder.ingest(event(["NSE_EQ|NOT_IN_NIFTY"]))
    snapshot = builder.build(now=NOW)
    assert snapshot.required_data_complete is False
    assert len(builder._quotes) == 0
