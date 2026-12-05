# Build from the repository root so the shared merge rules travel with the server:
#   docker compose -f sync_server/compose.yml build
# (or: docker build -f sync_server/Dockerfile .)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SYNC_DB=/data/sync.sqlite3 \
    SYNC_PORT=8080

WORKDIR /app

# Stdlib only: no pip install, no build toolchain in the image.
COPY sync_client.py /app/sync_client.py
COPY sync_server/sync_server.py /app/sync_server.py

RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin sync \
    && mkdir -p /data \
    && chown -R sync:sync /app /data

USER sync
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]

CMD ["python", "/app/sync_server.py"]
