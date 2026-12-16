from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.core.management import call_command
from opentelemetry.logs import SeverityNumber

from .utils import get_data_point

if TYPE_CHECKING:
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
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


def test_migration_events(log_exporter: InMemoryLogRecordExporter) -> None:
    call_command("migrate", "sessions", "zero", verbosity=0)
    log_exporter.clear()

    call_command("migrate", "sessions", verbosity=0)

    (log,) = log_exporter.get_finished_logs()
    record = log.log_record
    assert record.event_name == "django.migration"
    assert record.severity_number is SeverityNumber.INFO
    assert record.body == "Applied migration sessions.0001_initial"
    assert record.attributes == {
        "django.migration.app": "sessions",
        "django.migration.name": "0001_initial",
        "django.migration.operation": "apply",
        "django.db.alias": "default",
    }


def test_unapplied_migration_events(log_exporter: InMemoryLogRecordExporter) -> None:
    log_exporter.clear()

    call_command("migrate", "sessions", "zero", verbosity=0)
    call_command("migrate", "sessions", verbosity=0)

    logs = log_exporter.get_finished_logs()
    operations = [log.log_record.attributes["django.migration.operation"] for log in logs]
    assert operations == ["unapply", "apply"]
    assert logs[0].log_record.body == "Unapplied migration sessions.0001_initial"


def test_flush_emits_no_event(log_exporter: InMemoryLogRecordExporter) -> None:
    log_exporter.clear()

    call_command("flush", interactive=False, verbosity=0)

    assert log_exporter.get_finished_logs() == ()
