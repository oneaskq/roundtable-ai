FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.production_settings \
    ROUNDTABLE_ENV=production

WORKDIR /app

# Install Tesseract OCR (Chinese + English) for local PDF/screenshot text extraction.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.lock requirements-production.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements-production.txt

RUN groupadd --system roundtable \
    && useradd --system --gid roundtable --home-dir /app --shell /usr/sbin/nologin roundtable

COPY manage.py ./
COPY accounts/ ./accounts/
COPY config/ ./config/
COPY delivery/ ./delivery/
COPY operations/ ./operations/
COPY workspace/ ./workspace/
COPY static/ ./static/
COPY templates/ ./templates/
COPY deployment/entrypoint.sh ./deployment/entrypoint.sh

RUN sed -i 's/\r$//' /app/deployment/entrypoint.sh \
    && chmod +x /app/deployment/entrypoint.sh \
    && mkdir -p /app/data /app/staticfiles \
    && chmod 700 /app/data \
    && chown -R roundtable:roundtable /app

USER roundtable

EXPOSE 8000

ENTRYPOINT ["/app/deployment/entrypoint.sh"]
CMD ["web"]
