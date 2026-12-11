FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2 \
    ENABLE_GRPC_SERVER=true \
    PORT=8007

ENV UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"

# Install dependencies via uv (workspace lock)
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir uv

COPY . /app

RUN uv sync --all-packages

# Alembic config and migrations
COPY services/accounts-service/alembic.ini /app/alembic.ini
COPY services/accounts-service/alembic /app/alembic
RUN mkdir -p /app/alembic/versions

EXPOSE 8007 50055

CMD ["uvicorn", "accounts_service.main:app", "--host", "0.0.0.0", "--port", "8007"]
