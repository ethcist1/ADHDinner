FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY adhdinner ./adhdinner

# SQLite lives on the Fly volume mounted at /data (see fly.toml).
ENV ADHDINNER_DB=/data/adhdinner.db

EXPOSE 8080
# One worker process: SQLite on a single volume, low traffic. Threads handle concurrency.
CMD ["gunicorn", "adhdinner.app:app", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--timeout", "60"]
