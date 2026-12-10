"""Authentication metrics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from opentelemetry import metrics

if TYPE_CHECKING:
    from collections.abc import Mapping

meter: metrics.Meter = metrics.get_meter("django_opentelemetry")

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


@receiver(user_logged_in)
def on_user_logged_in(*, user: object, **_kwargs: Mapping[str, Any]) -> None:
    """Count the successful login, by the authentication backend that accepted the user."""
    attributes = {"django.auth.login.result": "success"}
    if backend := getattr(user, "backend", None):
        attributes["django.auth.backend"] = backend
    logins.add(1, attributes)


@receiver(user_login_failed)
def on_user_login_failed(**_kwargs: Mapping[str, Any]) -> None:
    """Count the failed login. The credentials are never recorded."""
    logins.add(1, {"django.auth.login.result": "failure"})


@receiver(user_logged_out)
def on_user_logged_out(**_kwargs: Mapping[str, Any]) -> None:
    """Count the logout."""
    logouts.add(1)
