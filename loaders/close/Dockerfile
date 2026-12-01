FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The loader is a small package: the entry point, three shared modules and one
# module per Close object. objects/ must exist for objects/__init__.py to import
# the per-object modules.
COPY main.py close_client.py close_fields.py close_bq.py ./
COPY objects ./objects

ENTRYPOINT ["python", "main.py"]
