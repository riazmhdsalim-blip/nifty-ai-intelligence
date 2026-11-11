"""Cloud entry point for the read-only NIFTY market monitor.

This service never places, modifies, or cancels broker orders.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request

from .cloud_auth import ApprovedToken, TokenApprovalError, request_token_approval, validate_approved_token
from .event_store import SQLiteEventStore
from .live_monitor import run as run_live_monitor
from .fifteen_minute_monitor import run_fifteen_minute_monitor
from .cloud_backtest import run_cloud_historical_backtest
from .paper_trading import PaperSettings, PaperTradingEngine

LOGGER = logging.getLogger("nifty_ai_intelligence.cloud")
INDIA_TZ = ZoneInfo("Asia/Kolkata")
CLOUD_CORRELATION_ID = "cloud-runtime"


def validate_backtest_dates(
    start_date: date,
    end_date: date,
    *,
    today: date | None = None,
) -> tuple[date, date]:
    """Validate one bounded Upstox 15-minute historical download request."""
    current_day = today or datetime.now(INDIA_TZ).date()
    if start_date < date(2022, 1, 1):
        raise ValueError("15-minute Upstox history is documented from January 2022")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    if (end_date - start_date).days > 30:
        raise ValueError("one request can cover at most 31 calendar days")
    if end_date > current_day:
        raise ValueError("end_date cannot be in the future")
    return start_date, end_date


def _configured_request_time() -> clock_time:
    raw = os.getenv("UPSTOX_TOKEN_REQUEST_TIME", "08:40").strip()
    try:
        hour, minute = (int(part) for part in raw.split(":", maxsplit=1))
        return clock_time(hour, minute)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("UPSTOX_TOKEN_REQUEST_TIME must use HH:MM in India time") from exc


class CloudRuntime:
    def __init__(self) -> None:
        self.database_path = os.getenv("NIFTY_EVENT_DB", "/var/data/agent_events.sqlite3")
        self.store = SQLiteEventStore(Path(self.database_path))
        self.token: ApprovedToken | None = None
        self.monitor_task: asyncio.Task[None] | None = None
        self.scheduler_task: asyncio.Task[None] | None = None
        self.backtest_task: asyncio.Task[None] | None = None
        self.backtest_state: dict[str, Any] = {"status": "idle"}
        self.request_time = _configured_request_time()
        self._stopping = False

    def _request_already_made(self, local_date: str) -> bool:
        events = self.store.read(CLOUD_CORRELATION_ID)
        requests = [
            event for event in events
            if event.event_type == "token_approval_request"
            and event.payload.get("local_date") == local_date
        ]
        if not requests:
            return False

        latest_request = requests[-1]
        if latest_request.payload.get("result") == "requested":
            approved_after_request = any(
                event.event_type == "token_approved"
                and event.occurred_at >= latest_request.occurred_at
                for event in events
            )
            # An approved token only exists in memory. If the service restarted,
            # request a fresh approval instead of assuming the lost token is usable.
            return not approved_after_request

        # Retry failed request attempts after a short cooldown, not every 30 seconds.
        if latest_request.payload.get("result") == "failed":
            age = (datetime.now(timezone.utc) - latest_request.occurred_at).total_seconds()
            return age < timedelta(minutes=5).total_seconds()
        return False

    async def request_daily_approval(self, local_date: str) -> None:
        client_id = os.getenv("UPSTOX_CLIENT_ID", "").strip()
        client_secret = os.getenv("UPSTOX_CLIENT_SECRET", "").strip()
        try:
            expiry = await asyncio.to_thread(
                request_token_approval, client_id, client_secret
            )
            self.store.append(
                "token_approval_request",
                CLOUD_CORRELATION_ID,
                {
                    "local_date": local_date,
                    "requested_at": datetime.now(timezone.utc).isoformat(),
                    "approval_window_expires_at": expiry.isoformat(),
                    "result": "requested",
                },
            )
            LOGGER.info("Daily Upstox approval request submitted; user approval is pending.")
        except Exception as exc:
            # Record only the exception class, never provider payloads or credentials.
            self.store.append(
                "token_approval_request",
                CLOUD_CORRELATION_ID,
                {
                    "local_date": local_date,
                    "requested_at": datetime.now(timezone.utc).isoformat(),
                    "result": "failed",
                    "error_type": type(exc).__name__,
                },
            )
            LOGGER.error("Daily Upstox approval request failed (%s).", type(exc).__name__)

    async def token_scheduler(self) -> None:
        while not self._stopping:
            now = datetime.now(INDIA_TZ)
            local_date = now.date().isoformat()
            if (
                now.weekday() < 5
                and now.timetz().replace(tzinfo=None) >= self.request_time
                and not self._request_already_made(local_date)
                and (self.token is None or self.token.expires_at <= datetime.now(timezone.utc))
            ):
                await self.request_daily_approval(local_date)
            await asyncio.sleep(30)

    async def accept_token(self, token: ApprovedToken) -> None:
        self.token = token
        self.store.append(
            "token_approved",
            CLOUD_CORRELATION_ID,
            {
                "issued_at": token.issued_at.isoformat(),
                "expires_at": token.expires_at.isoformat(),
                "received_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        if self.monitor_task and not self.monitor_task.done():
            self.monitor_task.cancel()
            try:
                await self.monitor_task
            except asyncio.CancelledError:
                pass
        self.monitor_task = asyncio.create_task(self._supervise_monitor(token))

    async def _run_read_only_services(self, token: ApprovedToken) -> None:
        tasks = [
            asyncio.create_task(
                run_live_monitor(
                    access_token=token.access_token,
                    database_path=self.database_path,
                )
            ),
            asyncio.create_task(
                run_fifteen_minute_monitor(
                    access_token=token.access_token,
                    database_path=self.database_path,
                    expires_at=token.expires_at,
                )
            ),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _supervise_monitor(self, token: ApprovedToken) -> None:
        try:
            while not self._stopping and datetime.now(timezone.utc) < token.expires_at:
                remaining = (token.expires_at - datetime.now(timezone.utc)).total_seconds()
                try:
                    await asyncio.wait_for(
                        self._run_read_only_services(token),
                        timeout=max(1, remaining),
                    )
                    return
                except asyncio.TimeoutError:
                    LOGGER.info("Upstox token expired; read-only market monitors stopped.")
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.store.append(
                        "monitor_restart",
                        CLOUD_CORRELATION_ID,
                        {
                            "at": datetime.now(timezone.utc).isoformat(),
                            "error_type": type(exc).__name__,
                        },
                    )
                    LOGGER.error("Read-only feed supervisor will retry (%s).", type(exc).__name__)
                    await asyncio.sleep(min(20, max(1, remaining)))
        finally:
            # Remove expired/replaced credentials from memory as soon as the task exits.
            if self.token is token:
                self.token = None

    async def _run_backtest(self, run_id: str, start_date: date, end_date: date, approved_token: ApprovedToken) -> None:
        def update_state(value: dict[str, Any]) -> None:
            self.backtest_state = value

        correlation_id = f"historical-backtest-{run_id}"
        self.store.append(
            "historical_backtest_started",
            correlation_id,
            {
                "run_id": run_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "started_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        try:
            result = await run_cloud_historical_backtest(
                access_token=approved_token.access_token,
                database_path=self.database_path,
                start_date=start_date,
                end_date=end_date,
                run_id=run_id,
                progress_callback=update_state,
            )
            self.backtest_state = {
                "status": "completed",
                "run_id": run_id,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "result": result,
            }
        except asyncio.CancelledError:
            self.backtest_state = {"status": "cancelled", "run_id": run_id}
            raise
        except Exception as exc:
            self.store.append(
                "historical_backtest_failed",
                correlation_id,
                {
                    "run_id": run_id,
                    "failed_at": datetime.now(timezone.utc).isoformat(),
                    "error_type": type(exc).__name__,
                },
            )
            self.backtest_state = {
                "status": "failed",
                "run_id": run_id,
                "error": "Historical download or backtest failed. Check the cloud event journal.",
                "error_type": type(exc).__name__,
            }

    def start_backtest(self, start_date: date, end_date: date) -> str:
        if self.token is None or self.token.expires_at <= datetime.now(timezone.utc):
            raise RuntimeError("A valid Upstox approval token is not active")
        if self.backtest_task and not self.backtest_task.done():
            raise RuntimeError("A historical backtest is already running")
        approved_token = self.token
        run_id = str(uuid4())
        self.backtest_state = {
            "status": "queued",
            "run_id": run_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }
        self.backtest_task = asyncio.create_task(
            self._run_backtest(run_id, start_date, end_date, approved_token)
        )
        return run_id

    def status(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        token_valid = self.token is not None and self.token.expires_at > now
        feed_running = self.monitor_task is not None and not self.monitor_task.done()
        return {
            "service": "nifty-ai-intelligence",
            "mode": "PAPER_ONLY",
            "token_valid": token_valid,
            "monitor_task_running": feed_running,
            "token_expires_at": self.token.expires_at.isoformat() if token_valid else None,
            "orders_enabled": False,
            "paper_trading_enabled": PaperSettings.from_environment().enabled,
            "execution_mode": "PAPER_ONLY",
            "historical_backtest": {key: value for key, value in self.backtest_state.items() if key != "result"},
        }

    async def start(self) -> None:
        self._stopping = False
        self.scheduler_task = asyncio.create_task(self.token_scheduler())

    async def stop(self) -> None:
        self._stopping = True
        for task in (self.scheduler_task, self.monitor_task, self.backtest_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = CloudRuntime()
    app.state.runtime = runtime
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


app = FastAPI(
    title="NIFTY AI Intelligence",
    description="NIFTY live market monitor with automated paper trading. No broker order execution is available.",
    lifespan=lifespan,
)


@app.get("/healthz")
async def health() -> dict[str, Any]:
    return {"ok": True, "service": "nifty-ai-intelligence"}


@app.get("/readyz")
async def readiness(request: Request) -> dict[str, Any]:
    runtime: CloudRuntime = request.app.state.runtime
    return runtime.status()



@app.post("/admin/backtest", status_code=202)
async def start_historical_backtest(request: Request) -> dict[str, str]:
    configured_secret = os.getenv("NIFTY_ADMIN_SECRET", "").strip()
    supplied_secret = request.headers.get("x-admin-secret", "")
    if not configured_secret or not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    runtime: CloudRuntime = request.app.state.runtime
    if runtime.token is None or runtime.token.expires_at <= datetime.now(timezone.utc) + timedelta(minutes=30):
        raise HTTPException(status_code=409, detail="A valid Upstox approval token with at least 30 minutes remaining is required")
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("JSON object required")
        start_date = date.fromisoformat(str(payload.get("start_date", "")))
        end_date = date.fromisoformat(str(payload.get("end_date", "")))
        validate_backtest_dates(start_date, end_date)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid dates or unsupported historical date range") from None

    try:
        run_id = runtime.start_backtest(start_date, end_date)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"status": "accepted", "run_id": run_id, "orders_enabled": "false"}


@app.get("/admin/backtest/status")
async def historical_backtest_status(request: Request) -> dict[str, Any]:
    configured_secret = os.getenv("NIFTY_ADMIN_SECRET", "").strip()
    supplied_secret = request.headers.get("x-admin-secret", "")
    if not configured_secret or not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    return request.app.state.runtime.backtest_state



@app.get("/admin/paper/status")
async def paper_trading_status(request: Request) -> dict[str, Any]:
    configured_secret = os.getenv("NIFTY_ADMIN_SECRET", "").strip()
    supplied_secret = request.headers.get("x-admin-secret", "")
    if not configured_secret or not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    runtime: CloudRuntime = request.app.state.runtime
    engine = PaperTradingEngine(runtime.store, None, settings=PaperSettings.from_environment())
    return engine.status()



@app.get("/admin/paper/trades")
async def paper_trade_history(request: Request) -> dict[str, Any]:
    configured_secret = os.getenv("NIFTY_ADMIN_SECRET", "").strip()
    supplied_secret = request.headers.get("x-admin-secret", "")
    if not configured_secret or not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        limit = int(request.query_params.get("limit", "100"))
    except ValueError:
        raise HTTPException(status_code=400, detail="limit must be an integer") from None
    runtime: CloudRuntime = request.app.state.runtime
    engine = PaperTradingEngine(runtime.store, None, settings=PaperSettings.from_environment())
    try:
        return {"mode": "PAPER_ONLY", "trades": engine.history(limit)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.post("/admin/paper/kill-switch")
async def set_paper_kill_switch(request: Request) -> dict[str, Any]:
    configured_secret = os.getenv("NIFTY_ADMIN_SECRET", "").strip()
    supplied_secret = request.headers.get("x-admin-secret", "")
    if not configured_secret or not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("active"), bool):
            raise ValueError("active must be a JSON boolean")
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Send JSON with active: true or false") from None
    runtime: CloudRuntime = request.app.state.runtime
    engine = PaperTradingEngine(runtime.store, None, settings=PaperSettings.from_environment())
    engine.set_kill_switch(payload["active"], source="admin_api")
    return {"paper_kill_switch_active": engine.status()["kill_switch_active"], "mode": "PAPER_ONLY"}


@app.post("/upstox/notifier/{webhook_secret}")
async def upstox_notifier(webhook_secret: str, request: Request) -> dict[str, str]:
    configured_secret = os.getenv("UPSTOX_WEBHOOK_SECRET", "").strip()
    if not configured_secret or not hmac.compare_digest(webhook_secret, configured_secret):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        payload = await request.json()
        token = validate_approved_token(
            payload,
            expected_client_id=os.getenv("UPSTOX_CLIENT_ID", "").strip(),
        )
    except (ValueError, TokenApprovalError):
        raise HTTPException(status_code=400, detail="Invalid Upstox token notification") from None

    runtime: CloudRuntime = request.app.state.runtime
    await runtime.accept_token(token)
    return {"status": "accepted", "mode": "read_only"}
