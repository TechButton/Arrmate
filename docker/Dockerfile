# Arrmate Dockerfile (used by docker/docker-compose.yml)
# Mirrors the top-level Dockerfile: stable Debian slim base, runtime deps only,
# runs as the unprivileged 'arrmate' user via gosu (see entrypoint.sh).
FROM python:3.12-slim

WORKDIR /app

# ffmpeg for H.265 transcoding, gosu for privilege drop
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    gosu \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt pyproject.toml ./
COPY src/ ./src/

# Runtime dependencies only (dev tools live in requirements-dev.txt)
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir -e .

# Data directory and non-root user (entrypoint re-chowns /data at runtime)
RUN mkdir -p /data \
    && groupadd -r arrmate \
    && useradd -r -g arrmate -d /app -s /sbin/nologin arrmate \
    && chown -R arrmate:arrmate /app /data

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD gosu arrmate python -c "import httpx; httpx.get('http://localhost:8000/health')" || exit 1

ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "arrmate.interfaces.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
