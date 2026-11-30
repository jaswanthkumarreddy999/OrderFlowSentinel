# OrderFlow Sentinel — the full POC stack in one container:
# Sentinel core, 7 simulated services, the fault injector and the dashboard.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    OFS_HOST=0.0.0.0

WORKDIR /app
COPY pyproject.toml README.md run.py ./
COPY sentinel ./sentinel
COPY simulator ./simulator
COPY evaluation ./evaluation
COPY dashboard ./dashboard
# Dependencies come from pyproject.toml (the single source of truth)
RUN pip install --no-cache-dir .

# Incidents + audit trail (SQLite) live here — mount a volume to keep them
RUN mkdir -p /app/data
VOLUME ["/app/data"]

# dashboard · sentinel · gateway..notification · fault injector · inventory fallback
EXPOSE 3000 9000 8001 8002 8003 8004 8005 8006 8010 8013

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/health', timeout=3)"

CMD ["python", "run.py"]
