from datetime import datetime, timezone

from nifty_ai_intelligence.dhan_instruments import DhanInstrument, DhanInstrumentSet
from nifty_ai_intelligence.dhan_websocket import DhanFeedEvent
from nifty_ai_intelligence.live_snapshot import LiveFeedSnapshotBuilder
from nifty_ai_intelligence.validation import validate_snapshot


NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)
LTT_MS = int(NOW.timestamp() * 1000)


def dhan_instruments():
    index = DhanInstrument("IDX_I", "13", "NIFTY 50", "INDEX")
    vix = DhanInstrument("IDX_I", "21", "INDIA VIX", "INDEX")
    constituents = tuple(
        DhanInstrument("NSE_EQ", str(1000 + i), f"STOCK{i:02d}", "EQUITY")
        for i in range(50)
    )
    return DhanInstrumentSet(index, vix, constituents)


def test_dhan_event_maps_into_shared_snapshot_builder_without_provider_translation():
    instruments = dhan_instruments()
    feeds = {}
    for key in instruments.all_quote_keys:
        is_index = key == instruments.index_key
        is_vix = key == instruments.vix_key
        ltp = 25000.0 if is_index else 15.0 if is_vix else 100.0
        feeds[key] = {
            "ltpc": {"ltp": ltp, "cp": ltp - 1.0, "ltt": LTT_MS},
            "volume": 123456,
        }

    event = DhanFeedEvent(
        received_at=NOW,
        provider_timestamp_ms=LTT_MS,
        message_type="live_feed",
        feeds=feeds,
        market_info={},
    )
    builder = LiveFeedSnapshotBuilder(instruments)
    builder.ingest(event)
    snapshot = builder.build(now=NOW)

    assert snapshot.required_data_complete is True
    assert snapshot.index_quote.instrument_key == "IDX_I|13"
    assert snapshot.index_quote.last_price == 25000.0
    assert snapshot.index_quote.previous_close == 24999.0
    assert snapshot.india_vix == 15.0
    assert len(snapshot.constituent_quotes) == 50
    assert all(q.volume == 123456 for q in snapshot.constituent_quotes)
    assert validate_snapshot(snapshot, now=NOW) == ()


def test_dhan_rest_index_quotes_combine_with_websocket_equities():
    from nifty_ai_intelligence.models import InstrumentQuote

    instruments = dhan_instruments()
    builder = LiveFeedSnapshotBuilder(instruments)
    equity_keys = instruments.constituent_keys
    feeds = {}
    for key in equity_keys:
        feeds[key] = {
            "ltpc": {"ltp": 100.5, "cp": 100.0, "ltt": LTT_MS},
            "volume": 12345,
        }
    builder.ingest(
        DhanFeedEvent(
            received_at=NOW,
            provider_timestamp_ms=LTT_MS,
            message_type="live_feed",
            feeds=feeds,
            market_info={},
        )
    )
    builder.ingest_quotes({
        instruments.index_key: InstrumentQuote(
            instruments.index_key, 25000.0, 24950.0, None, NOW
        ),
        instruments.vix_key: InstrumentQuote(
            instruments.vix_key, 14.5, 14.0, None, NOW
        ),
    })

    snapshot = builder.build(now=NOW)

    assert snapshot.required_data_complete is True
    assert snapshot.index_quote.last_price == 25000.0
    assert snapshot.index_quote.previous_close == 24950.0
    assert snapshot.india_vix == 14.5
    assert len(snapshot.constituent_quotes) == 50
    assert validate_snapshot(snapshot, now=NOW) == ()


def test_dhan_rest_index_quotes_do_not_hide_missing_index_data():
    from nifty_ai_intelligence.models import InstrumentQuote

    instruments = dhan_instruments()
    builder = LiveFeedSnapshotBuilder(instruments)
    feeds = {
        key: {
            "ltpc": {"ltp": 100.5, "cp": 100.0, "ltt": LTT_MS},
            "volume": 12345,
        }
        for key in instruments.constituent_keys
    }
    builder.ingest(
        DhanFeedEvent(NOW, LTT_MS, "live_feed", feeds, {})
    )
    builder.ingest_quotes({
        instruments.index_key: InstrumentQuote(
            instruments.index_key, 25000.0, 24950.0, None, NOW
        ),
    })

    snapshot = builder.build(now=NOW)

    assert snapshot.required_data_complete is False
    assert snapshot.india_vix is None
    assert any("Missing live feed quote: IDX_I|21" in note
               for note in snapshot.data_quality_notes)
