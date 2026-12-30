from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.utils import timezone
from opentelemetry.logs import SeverityNumber

from .utils import get_data_point

if TYPE_CHECKING:
    from django.tasks import signals, task
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
else:
    django_tasks = pytest.importorskip("django.tasks")
    task = django_tasks.task
    signals = django_tasks.signals


pytestmark = pytest.mark.django_db


@task
def noop_task() -> None:
    pass


@task
def enqueued_task() -> None:
    pass


@task
def failing_task() -> None:
    raise RuntimeError


@task
def late_task() -> None:
    pass


@task
def early_task() -> None:
    pass


@task
def unscheduled_task() -> None:
    pass


@task
def naive_start_task() -> None:
    pass


def attributes(task_name: str, backend: str, queue_name: str = "default") -> dict[str, str]:
    return {
        "messaging.system.name": "django_tasks",
        "messaging.destination.name": queue_name,
        "django.tasks.backend": backend,
        "django.tasks.task.name": f"{__name__}.{task_name}",
    }


SEND = {"messaging.operation.name": "enqueue"}
PROCESS = {"messaging.operation.name": "process"}


def test_task_enqueued(metric_reader: InMemoryMetricReader) -> None:
    expected = attributes("enqueued_task", "default") | SEND

    enqueued_task.enqueue()

    assert get_data_point(metric_reader, "messaging.client.sent.messages", expected).value == 1
    assert get_data_point(metric_reader, "django.tasks.pending", expected).value == 1


def test_task_enqueued_custom_params(metric_reader: InMemoryMetricReader) -> None:
    expected = attributes("enqueued_task", "secondary", "some_queue") | SEND

    enqueued_task.using(queue_name="some_queue", backend="secondary").enqueue()

    assert get_data_point(metric_reader, "messaging.client.sent.messages", expected).value == 1
    assert get_data_point(metric_reader, "django.tasks.pending", expected).value == 1


def test_task_execution(metric_reader: InMemoryMetricReader) -> None:
    sent = attributes("noop_task", "immediate") | SEND
    processed = attributes("noop_task", "immediate") | PROCESS

    noop_task.using(backend="immediate").enqueue()

    assert get_data_point(metric_reader, "messaging.client.sent.messages", sent).value == 1
    assert get_data_point(metric_reader, "django.tasks.pending", sent).value == 0
    assert get_data_point(metric_reader, "django.tasks.running", processed).value == 0
    assert get_data_point(metric_reader, "django.tasks.queue.duration", processed).count == 1
    assert get_data_point(metric_reader, "messaging.client.consumed.messages", processed).value == 1
    assert get_data_point(metric_reader, "messaging.process.duration", processed).count == 1


def test_task_failure(metric_reader: InMemoryMetricReader) -> None:
    processed = attributes("failing_task", "immediate") | PROCESS
    failed = processed | {"error.type": "RuntimeError"}

    failing_task.using(backend="immediate").enqueue()

    assert get_data_point(metric_reader, "django.tasks.running", processed).value == 0
    assert get_data_point(metric_reader, "messaging.client.consumed.messages", failed).value == 1
    assert get_data_point(metric_reader, "messaging.process.duration", failed).count == 1


def test_task_failure_event(log_exporter: InMemoryLogRecordExporter) -> None:
    failed = attributes("failing_task", "immediate") | PROCESS | {"error.type": "RuntimeError"}
    log_exporter.clear()

    result = failing_task.using(backend="immediate").enqueue()

    (log,) = log_exporter.get_finished_logs()
    record = log.log_record
    assert record.event_name == "django.tasks.task.failed"
    assert record.severity_number is SeverityNumber.ERROR
    assert record.body == f"Task {__name__}.failing_task failed"
    assert record.attributes is not None
    event_attributes = dict(record.attributes)
    stacktrace = event_attributes.pop("exception.stacktrace")
    assert isinstance(stacktrace, str)
    assert "RuntimeError" in stacktrace
    assert event_attributes == failed | {"exception.type": "RuntimeError", "messaging.message.id": result.id}


def test_successful_task_emits_no_event(log_exporter: InMemoryLogRecordExporter) -> None:
    log_exporter.clear()

    noop_task.using(backend="immediate").enqueue()

    assert log_exporter.get_finished_logs() == ()


def test_scheduled_task_started_late_records_the_delay(metric_reader: InMemoryMetricReader) -> None:
    processed = attributes("late_task", "default") | PROCESS
    run_after = timezone.now()
    result = late_task.using(run_after=run_after).enqueue()
    late = timedelta(seconds=90)
    started = dataclasses.replace(result, started_at=run_after + late)

    signals.task_started.send(sender=type(late_task.get_backend()), task_result=started)

    data_point = get_data_point(metric_reader, "django.tasks.schedule.delay", processed)
    assert data_point.count == 1
    assert data_point.sum == late.total_seconds()


def test_scheduled_task_started_before_its_time_records_no_negative_delay(
    metric_reader: InMemoryMetricReader,
) -> None:
    processed = attributes("early_task", "default") | PROCESS
    run_after = timezone.now()
    result = early_task.using(run_after=run_after).enqueue()
    started = dataclasses.replace(result, started_at=run_after - timedelta(seconds=30))

    signals.task_started.send(sender=type(early_task.get_backend()), task_result=started)

    data_point = get_data_point(metric_reader, "django.tasks.schedule.delay", processed)
    assert data_point.count == 1
    assert data_point.sum == 0


def test_task_without_run_after_records_no_delay(metric_reader: InMemoryMetricReader) -> None:
    processed = attributes("unscheduled_task", "immediate") | PROCESS

    unscheduled_task.using(backend="immediate").enqueue()

    assert get_data_point(metric_reader, "django.tasks.queue.duration", processed).count == 1
    with pytest.raises(AssertionError, match="No data point"):
        get_data_point(metric_reader, "django.tasks.schedule.delay", processed)


def test_scheduled_task_with_a_naive_start_time_records_no_delay(metric_reader: InMemoryMetricReader) -> None:
    processed = attributes("naive_start_task", "default") | PROCESS
    run_after = timezone.now()
    result = naive_start_task.using(run_after=run_after).enqueue()
    naive = timezone.make_naive(run_after)
    started = dataclasses.replace(result, enqueued_at=naive, started_at=naive)

    signals.task_started.send(sender=type(naive_start_task.get_backend()), task_result=started)

    with pytest.raises(AssertionError, match="No data point"):
        get_data_point(metric_reader, "django.tasks.schedule.delay", processed)
