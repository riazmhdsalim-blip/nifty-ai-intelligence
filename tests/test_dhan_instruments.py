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
