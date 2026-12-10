"""Migration metrics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models.signals import post_migrate
from django.dispatch import receiver
from opentelemetry import metrics

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.apps import AppConfig
    from django.db.migrations import Migration

meter: metrics.Meter = metrics.get_meter("django_opentelemetry")

migrations: metrics.Counter = meter.create_counter(
    "django.migrations",
    unit="{migration}",
    description="Number of migrations applied or unapplied.",
)


@receiver(post_migrate)
def on_post_migrate(
    *,
    sender: AppConfig,
    using: str,
    plan: list[tuple[Migration, bool]] | None = None,
    **_kwargs: Mapping[str, Any],
) -> None:
    """Count the migrations of ``sender`` in the plan that was executed.

    The signal is sent once per application, always with the whole plan, so only the migrations of
    ``sender`` are counted. ``flush`` sends it without a plan.
    """
    for migration, backwards in plan or ():
        if migration.app_label == sender.label:
            migrations.add(
                1,
                {
                    "django.migration.app": sender.label,
                    "django.migration.operation": "unapply" if backwards else "apply",
                    "django.db.alias": using,
                },
            )
