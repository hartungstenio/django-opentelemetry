from __future__ import annotations

import os
import sys
from io import StringIO
from typing import TYPE_CHECKING

import pytest
from django.core.management import CommandError, call_command
from opentelemetry.trace import StatusCode

if TYPE_CHECKING:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


class TestOTelCommandMixin:
    def test_execute_records_span(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()

        result = call_command("traced_command", stdout=StringIO())

        assert result == "done"
        (span,) = span_exporter.get_finished_spans()
        assert span.name == "traced_command"
        assert span.status.status_code is StatusCode.UNSET
        assert span.attributes is not None
        assert dict(span.attributes) == {
            "process.command_args": tuple(sys.argv),
            "process.executable.name": sys.argv[0],
            "process.exit.code": 0,
            "process.pid": os.getpid(),
            "handled": True,
        }

    def test_execute_records_command_error(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()

        with pytest.raises(CommandError):
            call_command("traced_command", fail="command_error")

        (span,) = span_exporter.get_finished_spans()
        assert span.status.status_code is StatusCode.ERROR
        assert span.attributes is not None
        assert span.attributes["error.type"] == "django.core.management.base.CommandError"
        assert span.attributes["process.exit.code"] == 3  # noqa: PLR2004
        assert [event.name for event in span.events] == ["exception"]

    def test_execute_records_unexpected_exception(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()

        with pytest.raises(ValueError, match="Failed on purpose"):
            call_command("traced_command", fail="exception")

        (span,) = span_exporter.get_finished_spans()
        assert span.status.status_code is StatusCode.ERROR
        assert span.attributes is not None
        assert span.attributes["error.type"] == "ValueError"
        assert span.attributes["process.exit.code"] == 1

    def test_execute_records_failed_exit(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()
        exit_code = 4

        with pytest.raises(SystemExit):
            call_command("traced_command", exit=exit_code)

        (span,) = span_exporter.get_finished_spans()
        assert span.status.status_code is StatusCode.ERROR
        assert span.attributes is not None
        assert span.attributes["error.type"] == "SystemExit"
        assert span.attributes["process.exit.code"] == exit_code
        assert span.events == ()

    def test_execute_records_successful_exit(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()

        with pytest.raises(SystemExit):
            call_command("traced_command", exit=0)

        (span,) = span_exporter.get_finished_spans()
        assert span.status.status_code is StatusCode.UNSET
        assert span.attributes is not None
        assert "error.type" not in span.attributes
        assert span.attributes["process.exit.code"] == 0
        assert span.events == ()

    def test_get_otel_span_attributes_can_be_overridden(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()

        call_command("traced_command", label="nightly", stdout=StringIO())

        (span,) = span_exporter.get_finished_spans()
        assert span.attributes is not None
        assert span.attributes["label"] == "nightly"
        assert span.attributes["process.pid"] == os.getpid()
