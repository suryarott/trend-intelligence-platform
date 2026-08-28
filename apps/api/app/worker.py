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
