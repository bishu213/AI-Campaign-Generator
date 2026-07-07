# app/core/celery_app.py
from celery import Celery
from app.core.config import settings

# Initialize Celery and explicitly tell it to use Redis
celery_app = Celery(
    "campaign_worker",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL
)

#Configuration tweaks for better performance
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)

# Tell Celery where to find your tasks
celery_app.autodiscover_tasks(["app.tasks.campaign_tasks"])