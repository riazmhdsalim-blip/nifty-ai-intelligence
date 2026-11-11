from datetime import datetime, timezone

import pytest

from nifty_ai_intelligence.event_store import EventStore, EventStoreError, SQLiteEventStore


def test_events_are_persisted_and_returned_in_append_order(tmp_path):
    path = tmp_path / "state" / "agent.sqlite3"
    store = SQLiteEventStore(path)
    stamp = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)

    first = store.append("snapshot_created", "session-1", {"snapshot_id": "s1"},
                         occurred_at=stamp, event_id="event-1")
    store.append("judge_decision", "session-1", {"verdict": "WAIT"},
                 occurred_at=stamp, event_id="event-2")

    # A new store instance proves the journal survives process-level object recreation.
    recovered = SQLiteEventStore(path).read("session-1")
    assert [event.event_id for event in recovered] == [first.event_id, "event-2"]
    assert recovered[1].payload == {"verdict": "WAIT"}


def test_event_ids_are_idempotency_keys_and_duplicates_are_rejected(tmp_path):
    store = SQLiteEventStore(tmp_path / "agent.sqlite3")
    store.append("order_intent", "session-1", {"intent": "test"}, event_id="same-id")
    with pytest.raises(EventStoreError, match="duplicate event_id"):
        store.append("order_intent", "session-1", {"intent": "test"}, event_id="same-id")


def test_invalid_payload_and_naive_timestamp_are_rejected(tmp_path):
    store = SQLiteEventStore(tmp_path / "agent.sqlite3")
    with pytest.raises(EventStoreError, match="safe JSON"):
        store.append("bad", "session-1", {"not_json": object()})
    with pytest.raises(ValueError, match="timezone-aware"):
        store.append("bad", "session-1", {}, occurred_at=datetime(2026, 11, 11))


def test_correlations_are_isolated(tmp_path):
    store = SQLiteEventStore(tmp_path / "agent.sqlite3")
    store.append("event", "session-a", {"value": 1})
    store.append("event", "session-b", {"value": 2})
    assert len(store.read("session-a")) == 1
    assert store.read("session-b")[0].payload == {"value": 2}


def test_sqlite_event_store_implements_provider_neutral_contract(tmp_path):
    store = SQLiteEventStore(tmp_path / "contract.sqlite3")
    assert isinstance(store, EventStore)
    event = store.append("recovery_probe", "paper-portfolio", {"safe": True})
    assert store.read("paper-portfolio") == (event,)
