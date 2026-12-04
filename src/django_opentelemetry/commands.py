"""Tracing of management commands."""

import os
import sys
from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.util.types import AttributeValue

from ._compat import override

if TYPE_CHECKING:
    from django.core.management.base import BaseCommand as _Base
else:
    _Base = object

tracer: trace.Tracer = trace.get_tracer(__name__)


def _exit_code(exc: SystemExit) -> int:
    """Return the exit code the interpreter uses for ``exc``."""
    if exc.code is None:
        return 0
    if isinstance(exc.code, int):
        return exc.code
    return 1


class OTelCommandMixin(_Base):
    """Run a management command inside a span, following the semantic conventions for CLI programs.

    The span is named after the command and is the current span while the command runs, so the
    command can add its own attributes to it with :func:`opentelemetry.trace.get_current_span`.
    Override :meth:`get_otel_span_attributes` to change the attributes the span starts with.

    Tracing is opt-in, per command, because a span that wraps a long-running command, such as a
    server or a worker, would never end and would become the parent of everything the command does.

    Usage::

        class Command(OTelCommandMixin, BaseCommand): ...
    """

    def get_otel_span_attributes(self, **options: Any) -> dict[str, AttributeValue]:  # noqa: ANN401, ARG002
        """Return the attributes the span starts with.

        Receives the options the command was called with, so an override can record them.
        """
        return {
            "process.command_args": sys.argv,
            "process.executable.name": sys.argv[0],
            "process.exit.code": 0,
            "process.pid": os.getpid(),
        }

    @override
    def execute(self, *args: Any, **options: Any) -> str | None:
        """Execute the command inside a span."""
        with tracer.start_as_current_span(
            self.__class__.__module__.rpartition(".")[2],
            attributes=self.get_otel_span_attributes(**options),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                return super().execute(*args, **options)
            except SystemExit as exc:
                # Not recorded as an exception: exiting is how a command ends, and exit code 0 is a success.
                if exit_code := _exit_code(exc):
                    span.set_attribute("error.type", type(exc).__qualname__)
                    span.set_attribute("process.exit.code", exit_code)
                    span.set_status(trace.StatusCode.ERROR)
                raise
            except Exception as exc:
                span.record_exception(exc)
                span.set_attribute("error.type", type(exc).__qualname__)
                span.set_attribute("process.exit.code", getattr(exc, "returncode", 1))
                span.set_status(trace.StatusCode.ERROR, str(exc))
                raise
