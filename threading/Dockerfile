# darpa-attribution-upload — Cloud Run job image
# Slim by design: the job talks to BigQuery, Secret Manager, Data Manager and
# Meta over REST, so it needs google-auth + requests and nothing else.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
# Priced clientco revenue map (lives in run-job/ in the repo, flat in the image).
COPY run-job/clientco_value.py .
# Imputed margin rows for the tours clientco publishes no static price for (the
# quote-based private tours). clientco_value imports this lazily; without it in the
# image those tours return None and pick_clientco() silently drops the booking.
COPY run-job/margin_imputation.py .

# Never run as root: Cloud Run accepts any uid, and the job writes nothing local.
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin uploader
USER 1000

ENTRYPOINT ["python", "main.py"]
