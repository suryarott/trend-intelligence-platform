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
# client_graph is also pulled in transitively by catalog (products.py's
# CSV-upload flow triggers a graph rebuild after rows land) — listed
# explicitly anyway so this registration list stays a complete, auditable
# picture of every task module rather than relying on import side effects.
from app.tasks import alerts  # noqa: E402,F401 — registers evaluate_alerts_task
from app.tasks import catalog  # noqa: E402,F401 — registers parse_catalog_csv
from app.tasks import client_graph  # noqa: E402,F401 — registers build_client_graph_task
from app.tasks import detection  # noqa: E402,F401 — registers the ingestion/detection pipeline
from app.tasks import lifecycle  # noqa: E402,F401 — registers compute_lifecycle_task
from app.tasks import mapping  # noqa: E402,F401 — registers map_products_to_trends_task
from app.tasks import opportunity  # noqa: E402,F401 — registers score_opportunities_task
from app.tasks import relevance  # noqa: E402,F401 — registers score_trend_relevance_task
from app.tasks import reports  # noqa: E402,F401 — registers send_scheduled_reports_task
from app.tasks import sources  # noqa: E402,F401 — registers source_health_check_task
