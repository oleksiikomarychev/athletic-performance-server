FROM python:3.12-slim

WORKDIR /app

# Install system dependencies if needed (none for now)

# Copy project metadata and sources
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir uv

ENV UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"

COPY . /app

RUN uv sync --all-packages

# Copy alembic config and migrations
COPY services/user-max-service/alembic /app/alembic
COPY services/user-max-service/alembic.ini /app/alembic.ini

ENV PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    PORT=8003

EXPOSE 8003

# Run migrations then start service
# CMD alembic upgrade head && \
CMD ["sh", "-c", "echo 'Starting user-max-service on port 8003' && uvicorn user_max_service.main:app --host 0.0.0.0 --port ${PORT}"]
