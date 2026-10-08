# A plain Python image: the web scraper (and with it Playwright and its ~1.5 GB browser image) was removed 2026-10-08. Nothing here needs a browser.
FROM python:3.12-slim
WORKDIR /app

# pip itself is a known-vulnerable version in some base images; upgrade it before installing anything.
RUN pip install --upgrade pip wheel
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
COPY . .
CMD ["celery", "-A", "app.celery_app", "worker", "--loglevel=info"]
