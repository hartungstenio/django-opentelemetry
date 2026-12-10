"""Tracing of management commands."""

from __future__ import annotations

import os
import sys
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from opentelemetry import context, metrics, trace
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE

from ._compat import override
from ._errors import exception_type

if TYPE_CHECKING:
    from contextvars import Token

    from django.core.management.base import BaseCommand as _Base
    from django.core.management.commands.migrate import Command as _MigrateBase
    from django.db.migrations import Migration
    from opentelemetry.util.types import AttributeValue
else:
    _Base = object
    _MigrateBase = object

tracer: trace.Tracer = trace.get_tracer("django_opentelemetry")
meter: metrics.Meter = metrics.get_meter("django_opentelemetry")

migration_duration: metrics.Histogram = meter.create_histogram(
    "django.migration.duration",
    unit="s",
    description="Duration of the migrations applied or unapplied.",
)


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
                    span.set_attribute(ERROR_TYPE, exception_type(exc))
                    span.set_attribute("process.exit.code", exit_code)
                    span.set_status(trace.StatusCode.ERROR)
                raise
            except Exception as exc:
                span.record_exception(exc)
                span.set_attribute(ERROR_TYPE, exception_type(exc))
                span.set_attribute("process.exit.code", getattr(exc, "returncode", 1))
                span.set_status(trace.StatusCode.ERROR, str(exc))
                raise


class _RunningMigration(NamedTuple):
    span: trace.Span
    token: Token[context.Context]
    start: float
    attributes: dict[str, AttributeValue]


class OTelMigrateMixin(_MigrateBase):
    """Measure each migration that ``migrate`` applies or unapplies.

    Each migration runs inside a span, and its duration is recorded in the ``django.migration.duration``
    histogram. Faked migrations are not measured, as they do not run.

    Django has no signal for single migrations, so the mixin hooks into the progress callback of the
    ``migrate`` command, which has to be overridden to use it. Add :class:`OTelCommandMixin` too to have
    the migration spans as children of a span for the whole command.

    Usage, in ``<app>/management/commands/migrate.py``::

        from django.core.management.commands import migrate


        class Command(OTelMigrateMixin, migrate.Command): ...
    """

    _otel_database: str = "default"
    _otel_running: _RunningMigration | None = None

    @override
    def handle(self, *args: Any, **options: Any) -> None:
        """Run the migrations, recording the one that fails."""
        self._otel_database = options["database"]
        try:
            super().handle(*args, **options)
        except Exception as exc:
            if running := self._otel_running:
                self._otel_running = None
                running.span.record_exception(exc)
                running.span.set_attribute(ERROR_TYPE, exception_type(exc))
                running.span.set_status(trace.StatusCode.ERROR, str(exc))
                self._otel_end(running, {**running.attributes, ERROR_TYPE: exception_type(exc)})
            raise

    @override
    def migration_progress_callback(
        self,
        action: str,
        migration: Migration | None = None,
        fake: bool = False,
    ) -> None:
        """Start the span of a migration when it starts, and end it when it succeeds."""
        super().migration_progress_callback(action, migration, fake)
        if fake or migration is None:
            return

        operation, _, stage = action.partition("_")
        if operation not in {"apply", "unapply"}:
            return

        if stage == "start":
            attributes: dict[str, AttributeValue] = {
                "django.migration.app": migration.app_label,
                "django.migration.operation": operation,
                "django.db.alias": self._otel_database,
            }
            span = tracer.start_span(
                f"{operation} {migration.app_label}.{migration.name}",
                attributes={**attributes, "django.migration.name": migration.name},
                record_exception=False,
                set_status_on_exception=False,
            )
            token = context.attach(trace.set_span_in_context(span))
            self._otel_running = _RunningMigration(span, token, time.monotonic(), attributes)
        elif stage == "success" and (running := self._otel_running):
            self._otel_running = None
            self._otel_end(running, running.attributes)

    @staticmethod
    def _otel_end(running: _RunningMigration, attributes: dict[str, AttributeValue]) -> None:
        """Record the duration of ``running`` and end its span."""
        migration_duration.record(time.monotonic() - running.start, attributes)
        context.detach(running.token)
        running.span.end()
