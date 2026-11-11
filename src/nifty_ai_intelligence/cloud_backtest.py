"""Run the historical NIFTY backtest on the cloud without a local workstation."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from .event_store import SQLiteEventStore
from .historical_backtest import walk_forward_backtest, load_historical_csv
from .historical_download import download_upstox_historical_dataset
from .instruments import InstrumentSet, resolve_nifty50_instruments


def _json_safe(value: Any) -> Any:
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float):
        # SQLiteEventStore rejects NaN and infinity. Convert undefined metrics to null.
        if value != value or value in (float("inf"), float("-inf")):
            return None
    return value


async def run_cloud_historical_backtest(
    *,
    access_token: str,
    database_path: str,
    start_date: date,
    end_date: date,
    run_id: str,
    progress_callback,
) -> dict[str, Any]:
    """Download history, calibrate on early sessions, and score a later holdout."""
    import asyncio

    if start_date < date(2022, 1, 1):
        raise ValueError("15-minute Upstox historical data is documented from January 2022")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    if (end_date - start_date).days > 30:
        raise ValueError("a single cloud backtest request is limited to 31 calendar days")

    store = SQLiteEventStore(Path(database_path))
    correlation_id = f"historical-backtest-{run_id}"
    progress_callback({"status": "resolving_instruments", "run_id": run_id})
    instruments = await asyncio.to_thread(resolve_nifty50_instruments)

    output = Path(database_path).parent / "historical" / f"nifty50_{start_date}_{end_date}.csv"
    progress_callback({"status": "downloading_history", "run_id": run_id})
    summary = await asyncio.to_thread(
        download_upstox_historical_dataset,
        access_token,
        instruments,
        start_date,
        end_date,
        output,
        max_workers=4,
    )
    store.append(
        "historical_dataset_downloaded",
        correlation_id,
        {
            "run_id": run_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "output_path": summary.output_path,
            "instruments": summary.instruments,
            "rows_written": summary.rows_written,
            "minute_request_windows": summary.minute_request_windows,
            "first_timestamp": summary.first_timestamp.isoformat(),
            "last_timestamp": summary.last_timestamp.isoformat(),
        },
    )

    progress_callback({"status": "validating_and_backtesting", "run_id": run_id})
    frames = await asyncio.to_thread(load_historical_csv, summary.output_path, instruments)
    report = await asyncio.to_thread(
        walk_forward_backtest,
        frames,
        instruments,
        training_fraction=0.70,
        minimum_training_trades=30,
        holding_horizons=(1, 2, 4),
    )
    safe_report = _json_safe(report)
    result = {
        "run_id": run_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "dataset": {
            "instruments": summary.instruments,
            "rows": summary.rows_written,
            "sessions": len({frame.timestamp.date() for frame in frames}),
            "aligned_15m_bars": len(frames),
        },
        "report": safe_report,
        "order_execution_enabled": False,
    }
    store.append("historical_backtest_completed", correlation_id, result)
    progress_callback({"status": "completed", "run_id": run_id, "result": result})
    return result
