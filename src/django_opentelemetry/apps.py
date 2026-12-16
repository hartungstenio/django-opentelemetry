"""Read by Django to configure :mod:`django_opentelemetry`."""

from __future__ import annotations

from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules
from django.utils.translation import gettext_lazy as _

from . import features
from ._compat import override


class OpenTelemetryConfig(AppConfig):
    """:mod:`django_opentelemetry` app configuration."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "django_opentelemetry"
    verbose_name = _("OpenTelemetry")

    @override
    def ready(self) -> None:
        """Register signals."""
        if features.should_collect_model_metrics():
            from .model_metrics import site  # noqa: PLC0415

            if module_name := features.model_metrics_module():
                autodiscover_modules(module_name, register_to=site)

        if features.should_collect_task_metrics():
            from . import task_signals  # noqa: F401, PLC0415

        if features.should_collect_auth_metrics():
            from . import auth_signals  # noqa: F401, PLC0415

        if features.should_collect_migration_metrics():
            from . import migration_signals  # noqa: F401, PLC0415

        return super().ready()
