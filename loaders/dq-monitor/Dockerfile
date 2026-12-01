# darpa-dq-monitor — one image, two roles
#   default entrypoint  -> hourly check run  (writes darpa_ops.dq_results)
#   monitor.status      -> /status endpoint  (reads darpa_ops.v_current_status)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY monitor ./monitor
COPY sql ./sql

# Read-only on the warehouse; the only write is dq_results bookkeeping.
ENTRYPOINT ["python", "-m", "monitor.runner"]
