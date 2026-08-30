from celery import Celery

from app.config import settings

celery_app = Celery(
    "trend_intel",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)


@celery_app.task(name="app.worker.ping")
def ping() -> str:
    """Smoke-test task — confirms the worker can pick up and execute a job."""
    return "pong"


# Imported last, not at the top: these modules do `from app.worker import
# celery_app` to register their tasks against this same instance. celery_app
# already exists in this module by the time these imports run, so it isn't a
# real cycle — but importing them before celery_app is defined would be.
from app.tasks import catalog  # noqa: E402,F401 — registers parse_catalog_csv
from app.tasks import detection  # noqa: E402,F401 — registers the ingestion/detection pipeline
