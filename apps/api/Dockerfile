FROM python:3.12-slim
WORKDIR /app
# pip itself is a known-vulnerable version in the base image; upgrade it before installing anything.
RUN pip install --upgrade pip
# DejaVu Sans for the purchase order PDFs (app/purchase_order_export.py): the built-in PDF fonts have no ₹.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
# torch installed separately, first, from PyTorch's own CPU-only wheel
# index — not left to PyPI's normal resolver. sentence-transformers just
# declares torch>=1.11.0 with no hint about CPU vs GPU, and PyPI's default
# "torch" wheel is the full CUDA build: a 526MB wheel plus a trail of
# nvidia-cudnn/cublas/nccl/nvshmem/triton packages (~2GB+ total) that a
# GPU-less container will never use. Hit for real: a rebuild here spent
# over 5 hours crawling through that download before being killed. This
# backend only ever runs sentence-transformers on CPU, so installing from
# the CPU index first means the later `pip install -r requirements.txt`
# sees torch>=1.11.0 already satisfied and never touches PyPI's GPU wheel
# at all.
RUN --mount=type=cache,target=/root/.cache/pip pip install torch --index-url https://download.pytorch.org/whl/cpu
# BuildKit cache mount, not --no-cache-dir: pip's download/wheel cache
# persists across builds without landing in the image layer itself. Found
# the hard way — a plain --no-cache-dir build re-downloads every wheel
# from scratch on every requirements.txt edit, even when the resolved
# versions don't change, which is what made adding pytrends/urllib3 above
# so slow the first time.
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
COPY . .
# Not root (docs/TECHNICAL_GAPS.md #9). The app user owns /app because celery beat writes its schedule file there; models and
# caches go to the user's home folder.
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
