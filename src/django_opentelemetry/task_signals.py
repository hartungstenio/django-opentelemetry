"""Task metrics and events."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

import django
from django.dispatch import receiver
from opentelemetry import logs, metrics
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE, ErrorTypeValues
from opentelemetry.semconv.attributes.exception_attributes import EXCEPTION_STACKTRACE, EXCEPTION_TYPE

from ._errors import class_path_type

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

if django.VERSION >= (6, 0):
    from django.tasks import signals as django_native_signals
else:
    django_native_signals = None  # type: ignore[assignment]

try:
    from django_tasks import signals as django_tasks_signals
except ImportError:
    django_tasks_signals = None  # type: ignore[assignment]


if django_native_signals or django_tasks_signals:
    meter: metrics.Meter = metrics.get_meter("django_opentelemetry")
    logger: logs.Logger = logs.get_logger("django_opentelemetry")

    sent_messages: metrics.Counter = meter.create_counter(
        "messaging.client.sent.messages",
        unit="{message}",
        description="Number of enqueued tasks.",
    )
    consumed_messages: metrics.Counter = meter.create_counter(
        "messaging.client.consumed.messages",
        unit="{message}",
        description="Number of tasks that finished running.",
    )
    process_duration: metrics.Histogram = meter.create_histogram(
        "messaging.process.duration",
        unit="s",
        description="Duration of the execution of tasks.",
    )
    queue_duration: metrics.Histogram = meter.create_histogram(
        "django.tasks.queue.duration",
        unit="s",
        description="Time tasks waited in the queue before they started running.",
    )
    schedule_delay: metrics.Histogram = meter.create_histogram(
        "django.tasks.schedule.delay",
        unit="s",
        description="Time scheduled tasks started running after their run_after.",
    )
    tasks_pending: metrics.UpDownCounter = meter.create_up_down_counter(
        "django.tasks.pending",
        unit="{task}",
        description="Number of tasks waiting to run.",
    )
    tasks_running: metrics.UpDownCounter = meter.create_up_down_counter(
        "django.tasks.running",
        unit="{task}",
        description="Number of tasks currently running.",
    )

    class _Task(Protocol):
        queue_name: str
        run_after: datetime | None

        @property
        def module_path(self) -> str: ...

    class _TaskError(Protocol):
        exception_class_path: str
        traceback: str

    class _TaskResult(Protocol):
        id: str
        status: str
        task: _Task
        backend: str
        enqueued_at: datetime | None
        started_at: datetime | None
        finished_at: datetime | None
        errors: Sequence[_TaskError]

    def _task_attributes(task_result: _TaskResult, operation_name: str) -> dict[str, str]:
        return {
            "messaging.system.name": "django_tasks",
            "messaging.destination.name": task_result.task.queue_name,
            "messaging.operation.name": operation_name,
            "django.tasks.backend": task_result.backend,
            "django.tasks.task.name": task_result.task.module_path,
        }

    def _is_aware(value: datetime) -> bool:
        return value.utcoffset() is not None

    def on_task_enqueued(*, task_result: _TaskResult, **_kwargs: Mapping[str, Any]) -> None:
        """Count the enqueued task, which is now pending."""
        task_attributes = _task_attributes(task_result, "enqueue")
        sent_messages.add(1, task_attributes)
        tasks_pending.add(1, task_attributes)

    def on_task_started(*, task_result: _TaskResult, **_kwargs: Mapping[str, Any]) -> None:
        """Move the task from pending to running, and record how long it waited in the queue.

        A task scheduled with ``run_after`` also records how long after that moment it started.
        """
        tasks_pending.add(-1, _task_attributes(task_result, "enqueue"))

        task_attributes = _task_attributes(task_result, "process")
        tasks_running.add(1, task_attributes)
        if task_result.enqueued_at and task_result.started_at:
            queue_duration.record(
                (task_result.started_at - task_result.enqueued_at).total_seconds(),
                task_attributes,
            )
        run_after = task_result.task.run_after
        # An aware and a naive time cannot be compared, and a metric must not fail the task.
        if run_after and task_result.started_at and _is_aware(run_after) == _is_aware(task_result.started_at):
            # The scheduler and the worker read different clocks: a task never starts early.
            delay = max((task_result.started_at - run_after).total_seconds(), 0.0)
            schedule_delay.record(delay, task_attributes)

    def _emit_task_failed(task_result: _TaskResult, task_attributes: Mapping[str, str]) -> None:
        """Emit the ``django.tasks.task.failed`` event, with the exception that made the task fail."""
        event_attributes = {**task_attributes, "messaging.message.id": task_result.id}
        if errors := task_result.errors:
            event_attributes[EXCEPTION_TYPE] = class_path_type(errors[-1].exception_class_path)
            event_attributes[EXCEPTION_STACKTRACE] = errors[-1].traceback
        logger.emit(
            event_name="django.tasks.task.failed",
            severity_number=logs.SeverityNumber.ERROR,
            body=f"Task {task_result.task.module_path} failed",
            attributes=event_attributes,
        )

    def on_task_finished(*, task_result: _TaskResult, **_kwargs: Mapping[str, Any]) -> None:
        """Count the finished task, which is no longer running, and record how long it ran."""
        task_attributes = _task_attributes(task_result, "process")
        tasks_running.add(-1, task_attributes)

        if task_result.status == "FAILED":
            errors = task_result.errors
            task_attributes[ERROR_TYPE] = (
                class_path_type(errors[-1].exception_class_path) if errors else ErrorTypeValues.OTHER.value
            )
            _emit_task_failed(task_result, task_attributes)

        consumed_messages.add(1, task_attributes)
        if task_result.started_at and task_result.finished_at:
            process_duration.record(
                (task_result.finished_at - task_result.started_at).total_seconds(),
                task_attributes,
            )

    if django_native_signals:
        receiver(django_native_signals.task_enqueued)(on_task_enqueued)
        receiver(django_native_signals.task_started)(on_task_started)
        receiver(django_native_signals.task_finished)(on_task_finished)

    if django_tasks_signals:
        receiver(django_tasks_signals.task_enqueued)(on_task_enqueued)
        receiver(django_tasks_signals.task_started)(on_task_started)
        receiver(django_tasks_signals.task_finished)(on_task_finished)
