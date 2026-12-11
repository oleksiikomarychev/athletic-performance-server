FROM python:3.12-slim

WORKDIR /app

# Install deps
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir uv

ENV UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"

COPY services/rpe-service /app
COPY services/rpe-service/pyproject.toml /app/pyproject.toml

RUN uv sync --all-packages

ENV PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    ENABLE_GRPC_SERVER=true \
    RPE_TABLE_PATH=/app/rpe_table.json

EXPOSE 8001 50051

CMD ["uvicorn", "rpe_service.main:app", "--host", "0.0.0.0", "--port", "8001", "--log-level", "info"]
