from datetime import datetime, timezone

from nifty_ai_intelligence.instruments import InstrumentSet
from nifty_ai_intelligence.live_monitor import _snapshot_payload
from nifty_ai_intelligence.live_snapshot import LiveFeedSnapshotBuilder
from nifty_ai_intelligence.websocket_feed import FeedEvent


def test_snapshot_payload_is_json_serializable_and_contains_all_constituents():
    now = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)
    stamp_ms = int(now.timestamp() * 1000)
    instruments = InstrumentSet(
        "NSE_INDEX|Nifty 50",
        "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|STOCK{i}" for i in range(50)),
        tuple(f"STOCK{i}" for i in range(50)),
    )
    feeds = {}
    for key in instruments.all_quote_keys:
        ltpc = {"ltp": 100.0, "cp": 99.0, "ltt": str(stamp_ms)}
        if key.startswith("NSE_INDEX|"):
            feeds[key] = {"fullFeed": {"indexFF": {"ltpc": ltpc}}}
        else:
            feeds[key] = {"fullFeed": {"marketFF": {"ltpc": ltpc, "vtt": "1000"}}}
    event = FeedEvent(now, stamp_ms, "live_feed", feeds, {})
    builder = LiveFeedSnapshotBuilder(instruments)
    builder.ingest(event)
    payload = _snapshot_payload(builder.build(now=now))
    assert len(payload["constituent_quotes"]) == 50
    assert payload["index_quote"]["observed_at"].endswith("+00:00")
