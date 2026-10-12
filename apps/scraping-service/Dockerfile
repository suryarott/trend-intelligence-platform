FROM python:3.12-slim
WORKDIR /app
# pip itself is a known-vulnerable version in the base image; upgrade it before installing anything.
RUN pip install --upgrade pip
COPY requirements.txt .
# BuildKit cache mount, not --no-cache-dir: same reasoning as apps/api/Dockerfile.
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
# Not root: a page parser and an HTTP client that fetch whatever address they are given.
RUN useradd --create-home --uid 10001 scraper && mkdir -p /data && chown scraper /data
COPY --chown=scraper . .
USER scraper
ENV SCRAPING_DB_PATH=/data/scraping.db
VOLUME /data
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=4)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
