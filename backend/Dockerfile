# ---- builder: produce a wheel of the app + resolve deps ----
FROM python:3.12-slim AS builder
WORKDIR /build
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir build && python -m build --wheel --outdir /dist

# ---- runtime: minimal, non-root, healthchecked ----
FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser
# Free, local OCR engine (default provider).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /dist /dist
RUN pip install --no-cache-dir /dist/*.whl pytesseract pillow "rapidocr-onnxruntime>=1.3,<2" && rm -rf /dist
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; \
import os; url='http://127.0.0.1:8000'+os.getenv('API_V1_PREFIX','/api/v1')+'/health'; \
sys.exit(0 if urllib.request.urlopen(url, timeout=2).status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
