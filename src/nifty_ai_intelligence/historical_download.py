"""Download Upstox historical NIFTY + constituent data into a validated CSV dataset."""
from __future__ import annotations

import csv
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .candles import Candle, UpstoxCandleDataClient
from .historical_backtest import CSV_COLUMNS, HistoricalDataError
from .instruments import InstrumentSet

INDIA_TZ = ZoneInfo("Asia/Kolkata")
MINUTE_WINDOW_DAYS = 28


class HistoricalDownloadError(RuntimeError):
    """Raised when any required historical instrument data cannot be downloaded."""


@dataclass(frozen=True)
class HistoricalDownloadSummary:
    output_path: str
    instruments: int
    rows_written: int
    first_timestamp: datetime
    last_timestamp: datetime
    minute_request_windows: int


def _date_windows(start_date: date, end_date: date) -> tuple[tuple[date, date], ...]:
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    windows: list[tuple[date, date]] = []
    cursor = start_date
    while cursor <= end_date:
        end = min(end_date, cursor + timedelta(days=MINUTE_WINDOW_DAYS - 1))
        windows.append((cursor, end))
        cursor = end + timedelta(days=1)
    return tuple(windows)


def download_upstox_historical_dataset(
    access_token: str,
    instruments: InstrumentSet,
    start_date: date,
    end_date: date,
    output_path: str | Path,
    *,
    max_workers: int = 4,
    client_factory: Callable[[], UpstoxCandleDataClient] | None = None,
) -> HistoricalDownloadSummary:
    """Download 15m bars plus prior daily closes for 51 instruments.

    One worker owns one HTTP client/session. 1–15 minute V3 requests are chunked
    into 28-day windows, below Upstox's documented one-month retrieval ceiling.
    The final CSV is atomically replaced only after every instrument succeeds.
    """
    if not access_token.strip() and client_factory is None:
        raise ValueError("access_token is required")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    if max_workers < 1 or max_workers > 6:
        raise ValueError("max_workers must be between 1 and 6")
    keys = (instruments.index_key, *instruments.constituent_keys)
    if len(keys) != 51 or len(set(keys)) != 51 or len(instruments.symbols) != 50:
        raise ValueError("InstrumentSet must contain the NIFTY index and 50 unique constituents")
    windows = _date_windows(start_date, end_date)
    daily_from = start_date - timedelta(days=30)
    factory = client_factory or (lambda: UpstoxCandleDataClient(access_token))

    def download_one(key: str) -> tuple[str, list[dict[str, object]]]:
        client = factory()
        daily = client.get_historical_daily_candles(key, daily_from, end_date)
        daily_closes: dict[date, float] = {
            candle.timestamp.astimezone(INDIA_TZ).date(): candle.close
            for candle in daily
        }
        if not daily_closes:
            raise HistoricalDownloadError(f"{key}: no daily candles available for prior closes")

        intraday: list[Candle] = []
        for window_start, window_end in windows:
            intraday.extend(
                client.get_historical_candles(key, 15, window_start, window_end)
            )
        if not intraday:
            raise HistoricalDownloadError(f"{key}: no 15-minute historical candles returned")

        rows: list[dict[str, object]] = []
        for candle in intraday:
            session_date = candle.timestamp.astimezone(INDIA_TZ).date()
            if session_date < start_date or session_date > end_date:
                continue
            previous_days = [day for day in daily_closes if day < session_date]
            if not previous_days:
                raise HistoricalDownloadError(
                    f"{key}: daily history does not contain a prior-session close for {session_date}"
                )
            previous_close = daily_closes[max(previous_days)]
            rows.append({
                "timestamp": candle.timestamp.isoformat(),
                "instrument_key": key,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
                "previous_close": previous_close,
            })
        if not rows:
            raise HistoricalDownloadError(f"{key}: no 15-minute bars within requested dates")
        return key, rows

    downloaded: dict[str, list[dict[str, object]]] = {}
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(download_one, key): key for key in keys}
        for future in as_completed(futures):
            key = futures[future]
            try:
                result_key, rows = future.result()
                if result_key != key:
                    failures.append(f"{key}: instrument response mismatch")
                else:
                    downloaded[key] = rows
            except Exception as exc:
                failures.append(f"{key}: {type(exc).__name__}: {exc}")

    if failures:
        raise HistoricalDownloadError(
            "historical download incomplete; " + "; ".join(sorted(failures))
        )
    if set(downloaded) != set(keys):
        raise HistoricalDownloadError("download did not return every required instrument")

    all_rows = [row for key in keys for row in downloaded[key]]
    all_rows.sort(key=lambda row: (str(row["timestamp"]), str(row["instrument_key"])))
    target = Path(output_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(all_rows)
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise HistoricalDownloadError(f"could not safely write historical CSV: {exc}") from exc

    # Re-load the finished file before reporting success; catches missing, duplicate,
    # malformed or misaligned instruments at any timestamp.
    from .historical_backtest import load_historical_csv
    try:
        frames = load_historical_csv(target, instruments)
    except HistoricalDataError as exc:
        target.unlink(missing_ok=True)
        raise HistoricalDownloadError(f"downloaded dataset failed integrity validation: {exc}") from exc

    return HistoricalDownloadSummary(
        output_path=str(target),
        instruments=len(keys),
        rows_written=len(all_rows),
        first_timestamp=frames[0].timestamp,
        last_timestamp=frames[-1].timestamp,
        minute_request_windows=len(windows),
    )
