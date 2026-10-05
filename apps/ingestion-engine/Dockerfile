# The official Playwright image, not python:3.12-slim + `playwright
# install --with-deps` — that install step downloads Chromium plus a long
# list of OS-level shared libraries (~400-600MB) on every image build.
# This base image already has all of that baked in for exactly this
# Playwright version, matching requirements.txt's pin — the same "don't
# make every dependency edit re-download a huge binary" lesson learned
# building apps/api's Dockerfile (torch, there), applied here from the start.
FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy
WORKDIR /app

# 2026-09-09: this used to also apt-get install a real Google Chrome
# binary here for Botasaurus's anti-detect fetch tier (app/scraping/
# antibot.py, removed the same day — see router.py's docstring for why).
# Nothing left in this image needs a browser beyond the Chromium/Firefox/
# WebKit the base image already bundles for Playwright.

# pip itself is a known-vulnerable version in the base image; upgrade it before installing anything.
RUN pip install --upgrade pip wheel
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
COPY . .
CMD ["celery", "-A", "app.celery_app", "worker", "--loglevel=info"]
