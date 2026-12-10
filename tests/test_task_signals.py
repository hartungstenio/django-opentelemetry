from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from .utils import get_data_point

if TYPE_CHECKING:
    from django.tasks import task
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
else:
    django_tasks = pytest.importorskip("django.tasks")
    task = django_tasks.task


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
    failed = processed | {"error.type": "builtins.RuntimeError"}

    failing_task.using(backend="immediate").enqueue()

    assert get_data_point(metric_reader, "django.tasks.running", processed).value == 0
    assert get_data_point(metric_reader, "messaging.client.consumed.messages", failed).value == 1
    assert get_data_point(metric_reader, "messaging.process.duration", failed).count == 1
