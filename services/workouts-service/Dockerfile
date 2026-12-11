FROM python:3.12-slim

WORKDIR /app

# Install deps
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir uv

ENV UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"

COPY . /app

RUN uv sync --all-packages

# Alembic
COPY services/workouts-service/alembic /app/alembic
COPY services/workouts-service/alembic.ini /app/alembic.ini
COPY services/workouts-service/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh

ENV PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    ENABLE_GRPC_SERVER=true \
    PORT=8004

EXPOSE 8004 50054

CMD ["/app/entrypoint.sh"]
