FROM python:3.13-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    vainfo \
    intel-media-va-driver \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md start_ui.py ./
COPY src ./src

RUN pip install --upgrade pip && pip install .

RUN mkdir -p /app/recordings

EXPOSE 8888/tcp 8443/tcp 554/tcp 8554/tcp 8802/tcp 8800/udp 1900/udp

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8888/api/status >/dev/null || exit 1

CMD ["wisi-ui", "--host", "0.0.0.0", "--port", "8888", "--no-browser", "--auto-connect"]
