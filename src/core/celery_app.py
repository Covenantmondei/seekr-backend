import ssl
import sys
from pathlib import Path

from celery import Celery

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from core.config import get_settings  # noqa: E402
from core.models import load_all_models  # noqa: E402

load_all_models()


def create_celery_app() -> Celery:
    settings = get_settings()
    broker_url = settings.redis_url.strip() or "memory://"
    backend_url = settings.redis_url.strip() if settings.redis_url.strip() else "cache+memory://"

    app = Celery(
        "seekr",
        broker=broker_url,
        backend=backend_url,
        include=["screening.tasks", "notifications.tasks"],
    )

    conf: dict[str, object] = {
        "task_serializer": "json",
        "accept_content": ["json"],
        "result_serializer": "json",
        "timezone": "UTC",
        "enable_utc": True,
        "task_acks_late": True,
        "worker_prefetch_multiplier": 1,
        "result_expires": 3600,
        "task_always_eager": settings.celery_task_always_eager,
        "task_eager_propagates": False,
        "broker_connection_retry_on_startup": True,
        "broker_transport_options": {
            "visibility_timeout": 3600,
            "socket_connect_timeout": 10,
            "socket_timeout": 15,
        },
    }

    if broker_url.startswith("rediss://"):
        ssl_opts = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
        conf["broker_use_ssl"] = ssl_opts
        conf["redis_backend_use_ssl"] = ssl_opts

    app.conf.update(**conf)
    return app


celery_app = create_celery_app()
