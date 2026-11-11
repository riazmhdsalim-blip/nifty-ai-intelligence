"""Cloud entry point for the read-only NIFTY market monitor.

This service never places, modifies, or cancels broker orders.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request

from .cloud_auth import ApprovedToken, TokenApprovalError, request_token_approval, validate_approved_token
from .event_store import SQLiteEventStore
from .live_monitor import run as run_live_monitor
from .fifteen_minute_monitor import run_fifteen_minute_monitor

LOGGER = logging.getLogger("nifty_ai_intelligence.cloud")
INDIA_TZ = ZoneInfo("Asia/Kolkata")
CLOUD_CORRELATION_ID = "cloud-runtime"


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

    def status(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        token_valid = self.token is not None and self.token.expires_at > now
        feed_running = self.monitor_task is not None and not self.monitor_task.done()
        return {
            "service": "nifty-ai-intelligence",
            "mode": "read_only",
            "token_valid": token_valid,
            "monitor_task_running": feed_running,
            "token_expires_at": self.token.expires_at.isoformat() if token_valid else None,
            "orders_enabled": False,
        }

    async def start(self) -> None:
        self._stopping = False
        self.scheduler_task = asyncio.create_task(self.token_scheduler())

    async def stop(self) -> None:
        self._stopping = True
        for task in (self.scheduler_task, self.monitor_task):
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
    description="Read-only cloud market-data monitor. No broker order execution is available.",
    lifespan=lifespan,
)


@app.get("/healthz")
async def health() -> dict[str, Any]:
    return {"ok": True, "service": "nifty-ai-intelligence"}


@app.get("/readyz")
async def readiness(request: Request) -> dict[str, Any]:
    runtime: CloudRuntime = request.app.state.runtime
    return runtime.status()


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
