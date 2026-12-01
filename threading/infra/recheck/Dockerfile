FROM python:3.12-slim

# Cloud Build builds amd64 natively; do not build this on an arm64 host without
# --platform=linux/amd64 or Cloud Run will fail with "Application failed to start".
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ./

# Every Google Ads resource group ships in the image: streams/framework.py plus one
# module per resource group (click_view, account, structure, granular, demographics,
# shopping). main.py imports them as `streams.*`, so the package must sit next to it.
COPY streams/ ./streams/

# The service-account key is mounted at /secrets/ads-key.json from Secret Manager
# (--set-secrets); it is never baked into the image.
ENTRYPOINT ["python", "main.py"]
