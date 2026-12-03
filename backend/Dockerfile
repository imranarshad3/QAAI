# Verity QA API.
#
# It owns a Playwright browser, a SQLite file and an in-process job queue, so it
# needs a long-lived process and cannot run on a serverless host.
#
# The base image ships the browser binaries, so the playwright package must be
# pinned to the same version or launches fail with "Executable doesn't exist".
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VERITY_HOST=0.0.0.0 \
    VERITY_BROWSER_HEADLESS=true \
    VERITY_DATA_DIR=/data \
    VERITY_CORS_ORIGINS="https://verity-qa.vercel.app,http://localhost:5173" \
    PORT=7860

WORKDIR /srv

COPY pyproject.toml ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

RUN pip install --break-system-packages --no-cache-dir . \
 && pip install --break-system-packages --no-cache-dir "playwright==1.65.3" \
 && mkdir -p /data && chmod 777 /data

EXPOSE 7860

# Tables are created at startup by the app's own lifespan; no migration step.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
