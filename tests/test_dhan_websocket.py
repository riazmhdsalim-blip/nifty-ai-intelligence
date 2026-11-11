import struct
import pytest
from nifty_ai_intelligence.dhan_websocket import DhanFeedError, decode_packet

def test_decode_ticker_packet_with_ltp_and_timestamp():
    packet = struct.pack("<BHBI", 2, 16, 1, 12345) + struct.pack("<fI", 22500.5, 1730000000)
    decoded = decode_packet(packet, key_by_exchange_id={(1, "12345"): "NSE_EQ|12345"})
    assert decoded["ltp"] == pytest.approx(22500.5)
    assert decoded["ltt"] == 1730000000
    assert decoded["key"] == "NSE_EQ|12345"

def test_decode_previous_close_packet():
    packet = struct.pack("<BHBI", 6, 16, 1, 12345) + struct.pack("<fI", 22000.0, 0)
    decoded = decode_packet(packet, key_by_exchange_id={(1, "12345"): "NSE_EQ|12345"})
    assert decoded["previous_close"] == pytest.approx(22000.0)

def test_unknown_security_is_ignored():
    packet = struct.pack("<BHBI", 2, 16, 1, 12345) + struct.pack("<fI", 22500.5, 1730000000)
    assert decode_packet(packet, key_by_exchange_id={}) is None

def test_truncated_packet_fails_closed():
    with pytest.raises(DhanFeedError):
        decode_packet(b"123", key_by_exchange_id={})

def test_decode_quote_packet():
    header = struct.pack("<BHBI", 4, 50, 1, 12345)
    payload = struct.pack("<fHIfIIIffff", 22500.5, 25, 1730000000, 22490.0, 100000, 2500, 3000, 22000.0, 0.0, 22600.0, 21900.0)
    # Packet fixture is intentionally only the documented quote fields used by the decoder.
    packet = header + payload
    decoded = decode_packet(packet, key_by_exchange_id={(1, "12345"): "NSE_EQ|12345"})
    assert decoded["ltp"] == pytest.approx(22500.5)
    assert decoded["volume"] == 100000


def test_decode_full_packet_uses_documented_ltt_and_volume_offsets():
    # Dhan v2 FULL packet: 8-byte header + 54-byte quote/OI section + 100-byte depth.
    header = struct.pack("<BHBI", 8, 162, 1, 12345)
    core = struct.pack(
        "<fHifiiiiiiffff",
        22510.25, 40, 1730000000, 22500.0, 125000, 3000, 4000,
        0, 0, 0, 22400.0, 0.0, 22600.0, 22300.0,
    )
    depth = bytes(100)
    packet = header + core + depth
    assert len(packet) == 162
    decoded = decode_packet(packet, key_by_exchange_id={(1, "12345"): "NSE_EQ|12345"})
    assert decoded["ltp"] == pytest.approx(22510.25)
    assert decoded["ltt"] == 1730000000
    assert decoded["volume"] == 125000
    assert decoded["kind"] == "full"


def test_decode_previous_close_is_float_and_open_interest_is_not_used_as_close():
    packet = struct.pack("<BHBI", 6, 16, 1, 12345) + struct.pack("<fI", 22450.75, 987654)
    decoded = decode_packet(packet, key_by_exchange_id={(1, "12345"): "NSE_EQ|12345"})
    assert decoded["previous_close"] == pytest.approx(22450.75)
    assert decoded["previous_close"] != 987654


def test_index_packet_is_kept_opaque_until_dhan_documents_its_layout():
    # Dhan v2 annexure names response code 1 but does not document its payload.
    # It must not be interpreted as ticker fields or a previous close.
    packet = struct.pack("<BHBI", 1, 32, 0, 13) + bytes(24)
    decoded = decode_packet(packet, key_by_exchange_id={(0, "13"): "IDX_I|13"})

    assert decoded == {"key": "IDX_I|13", "kind": "index_raw"}
    assert "ltp" not in decoded
    assert "ltt" not in decoded
    assert "previous_close" not in decoded



def test_websocket_subscription_contains_only_the_50_equity_constituents():
    from nifty_ai_intelligence.dhan_instruments import DhanInstrument, DhanInstrumentSet
    from nifty_ai_intelligence.dhan_websocket import websocket_subscribed_instruments

    instruments = DhanInstrumentSet(
        DhanInstrument("IDX_I", "13", "NIFTY 50", "INDEX"),
        DhanInstrument("IDX_I", "21", "INDIA VIX", "INDEX"),
        tuple(
            DhanInstrument("NSE_EQ", str(1000 + i), f"STOCK{i:02d}", "EQUITY")
            for i in range(50)
        ),
    )

    subscribed = websocket_subscribed_instruments(instruments)

    assert len(subscribed) == 50
    assert all(item.exchange_segment == "NSE_EQ" for item in subscribed)
    assert {item.security_id for item in subscribed} == {str(1000 + i) for i in range(50)}


@pytest.mark.parametrize(
    ("reason_code", "reason_text"),
    [
        (805, "maximum active WebSocket connections exceeded"),
        (806, "Data APIs subscription/access required"),
        (807, "access token expired"),
        (808, "invalid client ID"),
        (809, "authentication failed"),
    ],
)
def test_decode_dhan_server_disconnect_packet(reason_code, reason_text):
    packet = struct.pack("<BHBIH", 50, 10, 0, 0, reason_code)

    decoded = decode_packet(packet, key_by_exchange_id={})

    assert decoded == {
        "kind": "disconnect",
        "reason_code": reason_code,
        "reason": reason_text,
    }


def test_decode_dhan_server_disconnect_packet_rejects_truncation():
    packet = struct.pack("<BHBI", 50, 8, 0, 0)

    with pytest.raises(DhanFeedError, match="Truncated Dhan server-disconnection"):
        decode_packet(packet, key_by_exchange_id={})
