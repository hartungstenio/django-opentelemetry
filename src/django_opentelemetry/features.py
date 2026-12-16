"""Read settings."""

from __future__ import annotations

from django.conf import settings


def should_collect_model_metrics() -> bool:
    """Return if model metrics should be collected.

    Defaults to True.
    """
    return getattr(settings, "OTEL_MODEL_METRICS", True)


def model_metrics_module() -> str | None:
    """Return the name of the module autodiscovered in each app to register models for metrics.

    Defaults to ``"otel_metrics"``. ``None`` turns autodiscovery off.
    """
    return getattr(settings, "OTEL_MODEL_METRICS_MODULE", "otel_metrics")


def should_collect_task_metrics() -> bool:
    """Return if task metrics should be collected.

    Defaults to True.
    """
    return getattr(settings, "OTEL_TASK_METRICS", True)


def should_collect_auth_metrics() -> bool:
    """Return if authentication metrics should be collected.

    Defaults to True.
    """
    return getattr(settings, "OTEL_AUTH_METRICS", True)


def should_collect_migration_metrics() -> bool:
    """Return if migration metrics should be collected.

    Defaults to True.
    """
    return getattr(settings, "OTEL_MIGRATION_METRICS", True)


def should_add_auth_event_user_attributes() -> bool:
    """Return if the login event should have the id of the user and the address of the client.

    Defaults to False, as both are personal data.
    """
    return getattr(settings, "OTEL_AUTH_EVENT_USER_ATTRIBUTES", False)
