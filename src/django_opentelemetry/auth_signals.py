"""Authentication metrics and events."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth import BACKEND_SESSION_KEY
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from opentelemetry import logs, metrics
from opentelemetry.semconv.attributes.client_attributes import CLIENT_ADDRESS

from . import features

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.http import HttpRequest

meter: metrics.Meter = metrics.get_meter("django_opentelemetry")
logger: logs.Logger = logs.get_logger("django_opentelemetry")

logins: metrics.Counter = meter.create_counter(
    "django.auth.logins",
    unit="{login}",
    description="Number of login attempts.",
)
logouts: metrics.Counter = meter.create_counter(
    "django.auth.logouts",
    unit="{logout}",
    description="Number of logouts.",
)


def _emit(
    event_name: str,
    attributes: Mapping[str, str],
    severity: logs.SeverityNumber,
    request: HttpRequest | None,
    user: object = None,
) -> None:
    """Emit ``event_name``, with the user and the client only when the settings allow it."""
    event_attributes = dict(attributes)
    if features.should_add_auth_event_user_attributes():
        if (user_id := getattr(user, "pk", None)) is not None:
            event_attributes["user.id"] = str(user_id)
        if request is not None and (address := request.META.get("REMOTE_ADDR")):
            event_attributes[CLIENT_ADDRESS] = address
    logger.emit(event_name=event_name, severity_number=severity, attributes=event_attributes)


@receiver(user_logged_in)
def on_user_logged_in(*, request: HttpRequest | None, user: object, **_kwargs: Mapping[str, Any]) -> None:
    """Count the successful login, by the authentication backend that accepted the user, and emit its event."""
    attributes = {"django.auth.login.result": "success"}
    if backend := getattr(user, "backend", None):
        attributes["django.auth.backend"] = backend
    logins.add(1, attributes)
    _emit("django.auth.login", attributes, logs.SeverityNumber.INFO, request, user)


@receiver(user_login_failed)
def on_user_login_failed(*, request: HttpRequest | None = None, **_kwargs: Mapping[str, Any]) -> None:
    """Count the failed login and emit its event. The credentials are never recorded."""
    attributes = {"django.auth.login.result": "failure"}
    logins.add(1, attributes)
    _emit("django.auth.login", attributes, logs.SeverityNumber.WARN, request)


@receiver(user_logged_out)
def on_user_logged_out(*, request: HttpRequest | None, user: object, **_kwargs: Mapping[str, Any]) -> None:
    """Count the logout, by the authentication backend that logged the user in, and emit its event.

    The signal is sent before the session is flushed, so the backend is still in it. Logouts without a logged in
    user emit no event.
    """
    attributes: dict[str, str] = {}
    session = getattr(request, "session", None)
    if session is not None and (backend := session.get(BACKEND_SESSION_KEY)):
        attributes["django.auth.backend"] = backend
    logouts.add(1, attributes)
    if user is not None:
        _emit("django.auth.logout", attributes, logs.SeverityNumber.INFO, request, user)
