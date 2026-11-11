FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NIFTY_EVENT_DB=/var/data/agent_events.sqlite3

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --no-cache-dir .

EXPOSE 10000

CMD ["sh", "-c", "exec uvicorn nifty_ai_intelligence.cloud_service:app --host 0.0.0.0 --port ${PORT:-10000} --no-access-log"]
