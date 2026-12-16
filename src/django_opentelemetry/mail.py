"""Tracing, metrics and events of e-mail backends."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from opentelemetry import logs, metrics, trace
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE

from ._compat import override
from ._errors import exception_type

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from django.core.mail.backends.base import BaseEmailBackend as _Base
    from django.core.mail.message import EmailMessage
    from opentelemetry.util.types import AttributeValue
else:
    _Base = object

tracer: trace.Tracer = trace.get_tracer("django_opentelemetry")
meter: metrics.Meter = metrics.get_meter("django_opentelemetry")
logger: logs.Logger = logs.get_logger("django_opentelemetry")

messages: metrics.Counter = meter.create_counter(
    "django.mail.messages",
    unit="{message}",
    description="Number of e-mail messages the backend was asked to send.",
)
send_duration: metrics.Histogram = meter.create_histogram(
    "django.mail.send.duration",
    unit="s",
    description="Duration of the calls to send e-mail messages.",
)


def _emit_send_failed(attributes: Mapping[str, AttributeValue], total: int, failed: int) -> None:
    """Emit the ``django.mail.send.failed`` event.

    The message of the exception is left out, as the ones of :mod:`smtplib` have the addresses.
    """
    logger.emit(
        event_name="django.mail.send.failed",
        severity_number=logs.SeverityNumber.ERROR,
        body=f"Failed to send {failed} of {total} e-mail messages",
        attributes={**attributes, "django.mail.message.count": total, "django.mail.message.failed.count": failed},
    )


class OTelEmailBackendMixin(_Base):
    """Measure the e-mail messages an e-mail backend sends.

    Each call to :meth:`send_messages` runs inside a span, its duration is recorded in the
    ``django.mail.send.duration`` histogram, and its messages are counted in the ``django.mail.messages``
    counter, as a ``success`` or a ``failure``. When messages fail, the ``django.mail.send.failed`` event is emitted.
    Addresses, subjects and bodies are never recorded.

    Django has no signal for e-mails, so the backend in ``EMAIL_BACKEND`` has to be overridden to use it.

    Usage::

        from django.core.mail.backends import smtp


        class EmailBackend(OTelEmailBackendMixin, smtp.EmailBackend): ...
    """

    @override
    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        """Send the messages inside a span, counting the ones sent and the ones that failed.

        A backend that fails silently returns how many messages it sent, and the rest are counted as failures.
        When the backend raises an exception, there is no way to know how many messages it sent before it, so
        all of them are counted as failures, with ``error.type``.
        """
        total = len(email_messages)
        if not total:
            return super().send_messages(email_messages)

        attributes: dict[str, AttributeValue] = {
            "django.mail.backend": f"{type(self).__module__}.{type(self).__qualname__}",
        }
        # The alias in MAILERS, from Django 6.1 on. Backends created outside of MAILERS have none.
        if alias := getattr(self, "alias", None):
            attributes["django.mail.mailer"] = alias
        with tracer.start_as_current_span(
            "send_messages",
            kind=trace.SpanKind.CLIENT,
            attributes={**attributes, "django.mail.message.count": total},
        ) as span:
            start = time.monotonic()
            try:
                sent = super().send_messages(email_messages) or 0
            except Exception as exc:
                failure = {**attributes, ERROR_TYPE: exception_type(exc)}
                span.set_attribute(ERROR_TYPE, failure[ERROR_TYPE])
                send_duration.record(time.monotonic() - start, failure)
                messages.add(total, {**failure, "django.mail.result": "failure"})
                _emit_send_failed(failure, total, total)
                raise

            send_duration.record(time.monotonic() - start, attributes)
            if sent:
                messages.add(sent, {**attributes, "django.mail.result": "success"})
            if failed := total - sent:
                messages.add(failed, {**attributes, "django.mail.result": "failure"})
                _emit_send_failed(attributes, total, failed)
            return sent
