FROM python:3.12-slim
WORKDIR /app
# pip itself is a known-vulnerable version in the base image; upgrade it before installing anything.
RUN pip install --upgrade pip
COPY requirements.txt .
# BuildKit cache mount, not --no-cache-dir — same reasoning as
# apps/api/Dockerfile and apps/ingestion-engine/Dockerfile: pip's own
# download/wheel cache persists across builds without landing in the
# image layer itself.
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
COPY . .
CMD ["celery", "-A", "app.celery_app", "worker", "--loglevel=info"]
