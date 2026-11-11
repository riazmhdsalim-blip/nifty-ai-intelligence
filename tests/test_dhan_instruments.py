from nifty_ai_intelligence.dhan_instruments import resolve_nifty_option_contracts

def test_resolve_nifty_option_contracts_from_dhan_master():
    rows = [{
        "SEM_EXM_EXCH_ID": "NSE", "SEM_SEGMENT": "D", "SEM_INSTRUMENT_NAME": "OPTIDX",
        "UNDERLYING_SYMBOL": "NIFTY", "SEM_EXPIRY_DATE": "2026-11-12", "SEM_OPTION_TYPE": "CE",
        "SEM_SMST_SECURITY_ID": "999001", "SEM_LOT_UNITS": "65", "SEM_TICK_SIZE": "0.05",
        "SEM_STRIKE_PRICE": "25000", "SEM_CUSTOM_SYMBOL": "NIFTY 25000 CE",
    }]
    contracts = resolve_nifty_option_contracts(rows, expiry="2026-11-12")
    assert len(contracts) == 1
    assert contracts[0].security_id == "999001"
    assert contracts[0].lot_size == 65
    assert contracts[0].tick_size == 0.05
    assert contracts[0].option_type == "CE"

def test_resolve_nifty_option_contracts_does_not_mix_other_underlying():
    rows = [{
        "SEM_EXM_EXCH_ID": "NSE", "SEM_SEGMENT": "D", "SEM_INSTRUMENT_NAME": "OPTIDX",
        "UNDERLYING_SYMBOL": "BANKNIFTY", "SEM_EXPIRY_DATE": "2026-11-12",
        "SEM_OPTION_TYPE": "PE", "SEM_SMST_SECURITY_ID": "999002", "SEM_LOT_UNITS": "30",
        "SEM_TICK_SIZE": "0.05", "SEM_STRIKE_PRICE": "50000",
    }]
    try:
        resolve_nifty_option_contracts(rows, expiry="2026-11-12")
    except Exception as exc:
        assert "No NIFTY option contracts" in str(exc)
    else:
        raise AssertionError("BANKNIFTY contract must not be returned for NIFTY")

def test_nifty_contract_resolver_rejects_empty_underlying_non_nifty_symbol():
    rows = [{
        "SEM_EXM_EXCH_ID": "NSE", "SEM_SEGMENT": "D", "SEM_INSTRUMENT_NAME": "OPTIDX",
        "SEM_EXPIRY_DATE": "2026-11-12", "SEM_OPTION_TYPE": "CE",
        "SEM_SMST_SECURITY_ID": "999003", "SEM_LOT_UNITS": "65",
        "SEM_TICK_SIZE": "0.05", "SEM_STRIKE_PRICE": "25000",
        "SEM_CUSTOM_SYMBOL": "BANKNIFTY 50000 CE",
    }]
    try:
        resolve_nifty_option_contracts(rows, expiry="2026-11-12")
    except Exception as exc:
        assert "No NIFTY option contracts" in str(exc)
    else:
        raise AssertionError("Non-NIFTY contract must not be returned")


def test_resolve_nifty50_uses_exact_index_aliases_and_all_50_equities():
    import csv
    import io

    from nifty_ai_intelligence.dhan_instruments import resolve_nifty50_instruments

    symbols = [f"STOCK{i:02d}" for i in range(50)]
    constituent_csv = "Symbol\n" + "\n".join(symbols) + "\n"
    fields = [
        "SEM_EXM_EXCH_ID", "SEM_SEGMENT", "SEM_SMST_SECURITY_ID",
        "SEM_INSTRUMENT_NAME", "SEM_CUSTOM_SYMBOL", "SM_SYMBOL_NAME",
    ]
    rows = [
        ["NSE", "I", "13", "INDEX", "NIFTY 50", "NIFTY"],
        ["NSE", "I", "21", "INDEX", "INDIA VIX", "INDIA VIX"],
        ["NSE", "I", "25", "INDEX", "NIFTY BANK", "BANK NIFTY"],
        ["NSE", "I", "27", "INDEX", "FINNIFTY", "FINNIFTY"],
    ]
    rows.extend(["NSE", "E", str(1000 + i), "EQUITY", symbol, symbol] for i, symbol in enumerate(symbols))
    master_buffer = io.StringIO()
    writer = csv.writer(master_buffer)
    writer.writerow(fields)
    writer.writerows(rows)

    class Response:
        def __init__(self, text):
            self.content = text.encode("utf-8")

        def raise_for_status(self):
            return None

    class Session:
        def __init__(self):
            self.responses = [Response(master_buffer.getvalue()), Response(constituent_csv)]

        def get(self, *args, **kwargs):
            return self.responses.pop(0)

    resolved = resolve_nifty50_instruments(
        Session(), master_url="https://test/master.csv", constituents_url="https://test/nifty.csv"
    )
    assert resolved.index_key == "IDX_I|13"
    assert resolved.vix_key == "IDX_I|21"
    assert len(resolved.constituent_keys) == 50
    assert len(set(resolved.constituent_keys)) == 50
    assert resolved.symbols == tuple(sorted(symbols))


def test_resolve_nifty50_prefers_sem_trading_symbol_and_strips_nse_series_suffix():
    import csv
    import io

    from nifty_ai_intelligence.dhan_instruments import resolve_nifty50_instruments

    symbols = [
        "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
        "BAJAJ-AUTO", "BAJAJFINSV", "BAJFINANCE", "BEL", "BHARTIARTL",
        "BSE", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
        "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR",
        "ICICIBANK", "INDIGO", "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK",
        "LT", "M&M", "MARUTI", "MAXHEALTH", "NESTLEIND", "NTPC", "ONGC",
        "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN", "SUNPHARMA",
        "TATACONSUM", "TATASTEEL", "TCS", "TECHM", "TITAN", "TMPV", "TRENT",
        "ULTRACEMCO",
    ]
    constituent_csv = "Symbol\n" + "\n".join(symbols) + "\n"
    fields = [
        "SEM_EXM_EXCH_ID", "SEM_SEGMENT", "SEM_SMST_SECURITY_ID",
        "SEM_INSTRUMENT_NAME", "SEM_CUSTOM_SYMBOL", "SM_SYMBOL_NAME",
        "SEM_TRADING_SYMBOL", "SEM_SERIES",
    ]
    rows = [
        ["NSE", "I", "13", "INDEX", "NIFTY 50", "NIFTY", "NIFTY", ""],
        ["NSE", "I", "21", "INDEX", "INDIA VIX", "INDIA VIX", "INDIAVIX", ""],
    ]
    for i, symbol in enumerate(symbols):
        # The descriptive symbol name is deliberately not the exchange ticker.
        rows.append([
            "NSE", "E", str(10000 + i), "EQUITY",
            f"{symbol} display name", f"Company {i}",
            f"{symbol}-EQ", "EQ",
        ])
    master_buffer = io.StringIO()
    writer = csv.writer(master_buffer)
    writer.writerow(fields)
    writer.writerows(rows)

    class Response:
        def __init__(self, content):
            self.content = content.encode("utf-8")

        def raise_for_status(self):
            return None

    class Session:
        def __init__(self):
            self.responses = [Response(master_buffer.getvalue()), Response(constituent_csv)]

        def get(self, *args, **kwargs):
            return self.responses.pop(0)

    resolved = resolve_nifty50_instruments(
        Session(),
        master_url="https://test/master.csv",
        constituents_url="https://test/nifty.csv",
    )

    assert len(resolved.constituents) == 50
    assert resolved.symbols == tuple(sorted(symbols))
    assert resolved.constituents[0].security_id == str(10000 + symbols.index(resolved.symbols[0]))
