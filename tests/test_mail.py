from __future__ import annotations

from typing import TYPE_CHECKING, Any

import django
import pytest
from django.core import mail
from django.core.mail.backends import locmem
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.message import EmailMessage
from django.test import override_settings
from opentelemetry import trace
from opentelemetry.logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode

from django_opentelemetry.mail import OTelEmailBackendMixin

from .utils import get_data_point

if TYPE_CHECKING:
    from collections.abc import Sequence

    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


class Backend(OTelEmailBackendMixin, locmem.EmailBackend):
    pass


class _SendsAllButOne(BaseEmailBackend):
    """Fail silently on the last message."""

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        return len(email_messages) - 1


class PartialBackend(OTelEmailBackendMixin, _SendsAllButOne):
    pass


class _Raises(BaseEmailBackend):
    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:  # noqa: ARG002
        msg = "Connection refused"
        raise ConnectionRefusedError(msg)


class FailingBackend(OTelEmailBackendMixin, _Raises):
    pass


def _messages(count: int) -> list[EmailMessage]:
    return [EmailMessage("Subject", "Body", "from@example.com", ["to@example.com"]) for _ in range(count)]


def _count(metric_reader: InMemoryMetricReader, attributes: dict[str, Any], result: str) -> int:
    """Return how many messages were counted with ``attributes`` and ``result``."""
    data_point = get_data_point(metric_reader, "django.mail.messages", {**attributes, "django.mail.result": result})
    return int(data_point.value)


def test_sent_messages_are_measured(span_exporter: InMemorySpanExporter, metric_reader: InMemoryMetricReader) -> None:
    messages = _messages(2)
    span_exporter.clear()

    assert Backend().send_messages(messages) == len(messages)

    attributes = {"django.mail.backend": "tests.test_mail.Backend"}
    assert _count(metric_reader, attributes, "success") == len(messages)
    assert get_data_point(metric_reader, "django.mail.send.duration", attributes).count == 1

    (span,) = span_exporter.get_finished_spans()
    assert span.name == "send_messages"
    assert span.kind is SpanKind.CLIENT
    assert span.attributes is not None
    assert dict(span.attributes) == {**attributes, "django.mail.message.count": len(messages)}
    assert span.status.status_code is StatusCode.UNSET


@pytest.mark.skipif(django.VERSION < (6, 1), reason="MAILERS was added in Django 6.1")
@override_settings(MAILERS={"notifications": {"BACKEND": "tests.test_mail.Backend"}})
def test_mailer_alias_is_recorded(span_exporter: InMemorySpanExporter, metric_reader: InMemoryMetricReader) -> None:
    span_exporter.clear()

    mail.send_mail("Subject", "Body", "from@example.com", ["to@example.com"], using="notifications")

    attributes = {"django.mail.backend": "tests.test_mail.Backend", "django.mail.mailer": "notifications"}
    assert _count(metric_reader, attributes, "success") == 1
    assert get_data_point(metric_reader, "django.mail.send.duration", attributes).count == 1
    (span,) = span_exporter.get_finished_spans()
    assert span.attributes is not None
    assert span.attributes["django.mail.mailer"] == "notifications"


def test_messages_failed_silently_are_counted(
    span_exporter: InMemorySpanExporter,
    metric_reader: InMemoryMetricReader,
) -> None:
    messages = _messages(3)
    span_exporter.clear()

    assert PartialBackend().send_messages(messages) == len(messages) - 1

    attributes = {"django.mail.backend": "tests.test_mail.PartialBackend"}
    assert _count(metric_reader, attributes, "success") == len(messages) - 1
    assert _count(metric_reader, attributes, "failure") == 1
    assert get_data_point(metric_reader, "django.mail.send.duration", attributes).count == 1
    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code is StatusCode.UNSET


def test_backend_error_is_measured(span_exporter: InMemorySpanExporter, metric_reader: InMemoryMetricReader) -> None:
    messages = _messages(2)
    span_exporter.clear()

    with pytest.raises(ConnectionRefusedError, match="Connection refused"):
        FailingBackend().send_messages(messages)

    attributes = {"django.mail.backend": "tests.test_mail.FailingBackend", "error.type": "ConnectionRefusedError"}
    assert _count(metric_reader, attributes, "failure") == len(messages)
    assert get_data_point(metric_reader, "django.mail.send.duration", attributes).count == 1
    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes is not None
    assert span.attributes["error.type"] == "ConnectionRefusedError"
    assert [event.name for event in span.events] == ["exception"]


def test_no_messages_are_not_measured(span_exporter: InMemorySpanExporter) -> None:
    span_exporter.clear()

    assert Backend().send_messages([]) == 0

    assert span_exporter.get_finished_spans() == ()


def test_telemetry_uses_the_package_scope(
    span_exporter: InMemorySpanExporter, metric_reader: InMemoryMetricReader
) -> None:
    span_exporter.clear()

    Backend().send_messages(_messages(1))

    (span,) = span_exporter.get_finished_spans()
    assert span.instrumentation_scope is not None
    assert span.instrumentation_scope.name == "django_opentelemetry"
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None
    scopes = {
        scope_metric.scope.name
        for resource_metric in metrics_data.resource_metrics
        for scope_metric in resource_metric.scope_metrics
        if any(metric.name == "django.mail.messages" for metric in scope_metric.metrics)
    }
    assert scopes == {"django_opentelemetry"}


def test_backend_error_emits_event(
    span_exporter: InMemorySpanExporter, log_exporter: InMemoryLogRecordExporter
) -> None:
    span_exporter.clear()
    log_exporter.clear()

    with pytest.raises(ConnectionRefusedError):
        FailingBackend().send_messages(_messages(2))

    (log,) = log_exporter.get_finished_logs()
    record = log.log_record
    assert record.event_name == "django.mail.send.failed"
    assert record.severity_number is SeverityNumber.ERROR
    assert record.body == "Failed to send 2 of 2 e-mail messages"
    assert record.attributes == {
        "django.mail.backend": "tests.test_mail.FailingBackend",
        "error.type": "ConnectionRefusedError",
        "django.mail.message.count": 2,
        "django.mail.message.failed.count": 2,
    }
    (span,) = span_exporter.get_finished_spans()
    assert record.context is not None
    assert trace.get_current_span(record.context).get_span_context() == span.get_span_context()


def test_messages_failed_silently_emit_event(log_exporter: InMemoryLogRecordExporter) -> None:
    log_exporter.clear()

    PartialBackend().send_messages(_messages(3))

    (log,) = log_exporter.get_finished_logs()
    assert log.log_record.event_name == "django.mail.send.failed"
    assert log.log_record.body == "Failed to send 1 of 3 e-mail messages"
    assert log.log_record.attributes == {
        "django.mail.backend": "tests.test_mail.PartialBackend",
        "django.mail.message.count": 3,
        "django.mail.message.failed.count": 1,
    }


def test_sent_messages_emit_no_event(log_exporter: InMemoryLogRecordExporter) -> None:
    log_exporter.clear()

    Backend().send_messages(_messages(2))

    assert log_exporter.get_finished_logs() == ()
