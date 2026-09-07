# The official Playwright image, not python:3.12-slim + `playwright
# install --with-deps` — that install step downloads Chromium plus a long
# list of OS-level shared libraries (~400-600MB) on every image build.
# This base image already has all of that baked in for exactly this
# Playwright version, matching requirements.txt's pin — the same "don't
# make every dependency edit re-download a huge binary" lesson learned
# building apps/api's Dockerfile (torch, there), applied here from the start.
FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy
WORKDIR /app

# Botasaurus's anti-detect fetch tier (app/scraping/antibot.py) drives a
# real Google Chrome directly over the DevTools Protocol — that's the
# actual anti-detection mechanism (no Selenium/Playwright automation
# flags for a bot-detection system to fingerprint), so it needs the real
# browser installed, not the Chromium build Playwright already bundles.
RUN apt-get update && apt-get install -y --no-install-recommends wget gnupg ca-certificates \
    && wget -q -O /usr/share/keyrings/google-chrome.asc https://dl.google.com/linux/linux_signing_key.pub \
    && gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg /usr/share/keyrings/google-chrome.asc \
    && rm /usr/share/keyrings/google-chrome.asc \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] http://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
COPY . .
CMD ["celery", "-A", "app.celery_app", "worker", "--loglevel=info"]
