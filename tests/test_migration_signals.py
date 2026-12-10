from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.core.management import call_command

from .utils import get_data_point

if TYPE_CHECKING:
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

pytestmark = pytest.mark.django_db(transaction=True)


def _count(metric_reader: InMemoryMetricReader, operation: str, app: str = "sessions") -> int:
    """Return the cumulative count of ``operation`` on ``app``, or 0 when nothing was counted yet."""
    attributes = {"django.migration.app": app, "django.migration.operation": operation, "django.db.alias": "default"}
    try:
        return get_data_point(metric_reader, "django.migrations", attributes).value
    except AssertionError:
        return 0


def test_migrations_unapplied_and_applied(metric_reader: InMemoryMetricReader) -> None:
    applied = _count(metric_reader, "apply")
    unapplied = _count(metric_reader, "unapply")
    other_apps = _count(metric_reader, "apply", app="auth")

    call_command("migrate", "sessions", "zero", verbosity=0)
    call_command("migrate", "sessions", verbosity=0)

    assert _count(metric_reader, "unapply") == unapplied + 1
    assert _count(metric_reader, "apply") == applied + 1
    assert _count(metric_reader, "apply", app="auth") == other_apps


def test_flush_counts_nothing(metric_reader: InMemoryMetricReader) -> None:
    applied = _count(metric_reader, "apply")

    call_command("flush", interactive=False, verbosity=0)

    assert _count(metric_reader, "apply") == applied
