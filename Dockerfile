# RefSentinel web app and API. One container: FastAPI serves the page, the REST API and the
# claim verifier (CPU). Port 7860 is what Hugging Face Spaces expects; override with PORT.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=7860 \
    HOME=/home/app \
    REFSENTINEL_CACHE=/home/app/.cache/refsentinel/http.db \
    REFSENTINEL_VERIFIER=/home/app/models/claim-verifier

# CPU-only torch keeps the image near 1 GB instead of pulling CUDA libraries
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2,<3"

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install ".[api,mcp,claims]"

# Spaces run the container as uid 1000
RUN useradd --create-home --uid 1000 app
COPY --chown=app:app docker/start.sh /app/start.sh
USER app
RUN mkdir -p /home/app/models /home/app/.cache/refsentinel

EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=4)"
CMD ["/bin/sh", "/app/start.sh"]
