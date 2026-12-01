# darpa-mmm-learn — Cloud Run job image.
#
# Build from `engine/` (the directory holding both `src/` and `requirements.txt`),
# NOT from this directory:
#
#     cd engine
#     docker build -f jobs/mmm-learn/Dockerfile -t darpa-mmm-learn .
#
# The layout is what `main.py` looks for: `/app/main.py` beside `/app/src`, so
# `engine_src()` resolves to `/app/src` and learn.py (+ module/features it
# imports) is importable flat.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY src/ src/
COPY jobs/mmm-learn/main.py ./main.py
ENTRYPOINT ["python", "main.py"]

