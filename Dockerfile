FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-spa \
        poppler-utils \
        libreoffice-writer \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 docagent \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin docagent

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY data/sintetico/v1 ./data/sintetico/v1
# Scripts del harness P6 (worker lento para SIGKILL y smoke real opcional).
COPY scripts ./scripts

# [dev] incluye pytest para correr los tests de integración dentro de la imagen
# (Tesseract y LibreOffice reales); la imagen también lleva el dataset sintético
# versionado en /app/data/sintetico/v1 para `docagent seed` y el smoke.
RUN pip install ".[dev]" \
    && mkdir -p /app/var/datos \
    && chown -R docagent:docagent /app

USER docagent

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 \
    CMD ["python", "-m", "docagent.healthcheck"]

CMD ["docagent", "serve", "--host", "0.0.0.0", "--port", "8000"]
