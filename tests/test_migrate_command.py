from __future__ import annotations

from io import StringIO
from typing import TYPE_CHECKING, Any

import pytest
from django.core.management import call_command
from django.db.migrations import Migration
from opentelemetry.trace import StatusCode

from .utils import get_data_point

if TYPE_CHECKING:
    from collections.abc import Generator

    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

pytestmark = pytest.mark.django_db(transaction=True)

ATTRIBUTES = {"django.migration.app": "sessions", "django.db.alias": "default"}


def _count(metric_reader: InMemoryMetricReader, attributes: dict[str, Any]) -> int:
    """Return how many durations were recorded with ``attributes``, or 0 when none was."""
    try:
        return get_data_point(metric_reader, "django.migration.duration", attributes).count
    except AssertionError:
        return 0


@pytest.fixture
def unapplied_sessions() -> Generator[None, Any, None]:
    """Unapply the migrations of ``sessions``, and apply them back afterwards."""
    call_command("migrate", "sessions", "zero", verbosity=0)
    try:
        yield
    finally:
        call_command("migrate", "sessions", verbosity=0)


def test_migrations_are_measured(span_exporter: InMemorySpanExporter, metric_reader: InMemoryMetricReader) -> None:
    applied = _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "apply"})
    unapplied = _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "unapply"})
    span_exporter.clear()

    call_command("traced_migrate", "sessions", "zero", stdout=StringIO())
    call_command("traced_migrate", "sessions", stdout=StringIO())

    assert _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "unapply"}) == unapplied + 1
    assert _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "apply"}) == applied + 1

    unapply, unapply_command, apply, apply_command = span_exporter.get_finished_spans()
    assert unapply.name == "unapply sessions.0001_initial"
    assert apply.name == "apply sessions.0001_initial"
    assert apply.attributes is not None
    assert dict(apply.attributes) == {
        **ATTRIBUTES,
        "django.migration.operation": "apply",
        "django.migration.name": "0001_initial",
    }
    assert apply.status.status_code is StatusCode.UNSET
    assert unapply.parent is not None
    assert unapply.parent.span_id == unapply_command.context.span_id
    assert apply.parent is not None
    assert apply.parent.span_id == apply_command.context.span_id


@pytest.mark.usefixtures("unapplied_sessions")
def test_fake_migrations_are_not_measured(
    span_exporter: InMemorySpanExporter,
    metric_reader: InMemoryMetricReader,
) -> None:
    applied = _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "apply"})
    span_exporter.clear()

    call_command("traced_migrate", "sessions", fake=True, stdout=StringIO())

    assert _count(metric_reader, {**ATTRIBUTES, "django.migration.operation": "apply"}) == applied
    assert [span.name for span in span_exporter.get_finished_spans()] == ["traced_migrate"]
    call_command("migrate", "sessions", "zero", fake=True, verbosity=0)


@pytest.mark.usefixtures("unapplied_sessions")
def test_failed_migration_is_measured(
    span_exporter: InMemorySpanExporter,
    metric_reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attributes = {**ATTRIBUTES, "django.migration.operation": "apply", "error.type": "ValueError"}
    failed = _count(metric_reader, attributes)
    span_exporter.clear()

    def fail(*_args: Any, **_kwargs: Any) -> None:  # noqa: ANN401
        msg = "Failed on purpose"
        raise ValueError(msg)

    monkeypatch.setattr(Migration, "apply", fail)
    with pytest.raises(ValueError, match="Failed on purpose"):
        call_command("traced_migrate", "sessions", stdout=StringIO())
    monkeypatch.undo()

    assert _count(metric_reader, attributes) == failed + 1
    migration, _command = span_exporter.get_finished_spans()
    assert migration.name == "apply sessions.0001_initial"
    assert migration.status.status_code is StatusCode.ERROR
    assert migration.attributes is not None
    assert migration.attributes["error.type"] == "ValueError"
    assert [event.name for event in migration.events] == ["exception"]
