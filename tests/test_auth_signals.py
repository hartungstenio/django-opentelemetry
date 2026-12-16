from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.backends.db import SessionStore
from django.test import override_settings
from opentelemetry.logs import SeverityNumber

from .utils import get_data_point

if TYPE_CHECKING:
    from django.http import HttpRequest
    from django.test import Client, RequestFactory
    from opentelemetry.sdk.logs import ReadableLogRecord
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

pytestmark = pytest.mark.django_db


@pytest.fixture
def user() -> User:
    return User.objects.create_user(username="someone", password="correct")  # noqa: S106


@pytest.fixture
def request_(rf: RequestFactory) -> HttpRequest:
    request = rf.post("/login/", REMOTE_ADDR="203.0.113.7")
    request.session = SessionStore()
    return request


def _event(log_exporter: InMemoryLogRecordExporter, event_name: str = "django.auth.login") -> ReadableLogRecord:
    (log,) = log_exporter.get_finished_logs()
    assert log.log_record.event_name == event_name
    return log


def _logged_in(request: HttpRequest, user: User) -> HttpRequest:
    request.user = user
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return request


def test_user_logged_in(metric_reader: InMemoryMetricReader, client: Client, user: User) -> None:
    expected = {
        "django.auth.login.result": "success",
        "django.auth.backend": "django.contrib.auth.backends.ModelBackend",
    }

    assert client.login(username=user.username, password="correct")  # noqa: S106

    assert get_data_point(metric_reader, "django.auth.logins", expected).value == 1


def test_user_login_failed(metric_reader: InMemoryMetricReader, client: Client, user: User) -> None:
    assert not client.login(username=user.username, password="wrong")  # noqa: S106

    assert get_data_point(metric_reader, "django.auth.logins", {"django.auth.login.result": "failure"}).value == 1


def test_user_logged_out(metric_reader: InMemoryMetricReader, client: Client, user: User) -> None:
    client.force_login(user)

    client.logout()

    expected = {"django.auth.backend": "django.contrib.auth.backends.ModelBackend"}
    assert get_data_point(metric_reader, "django.auth.logouts", expected).value == 1


def test_login_event(log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User) -> None:
    log_exporter.clear()

    login(request_, authenticate(request_, username=user.username, password="correct"))  # noqa: S106

    record = _event(log_exporter).log_record
    assert record.severity_number is SeverityNumber.INFO
    assert record.body == "User logged in"
    assert record.attributes == {
        "django.auth.login.result": "success",
        "django.auth.backend": "django.contrib.auth.backends.ModelBackend",
    }


def test_failed_login_event(log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User) -> None:
    log_exporter.clear()

    assert authenticate(request_, username=user.username, password="wrong") is None  # noqa: S106

    record = _event(log_exporter).log_record
    assert record.severity_number is SeverityNumber.WARN
    assert record.body == "Login failed"
    assert record.attributes == {"django.auth.login.result": "failure"}


@override_settings(OTEL_AUTH_EVENT_USER_ATTRIBUTES=True)
def test_login_event_with_user_attributes(
    log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User
) -> None:
    log_exporter.clear()

    login(request_, authenticate(request_, username=user.username, password="correct"))  # noqa: S106

    assert _event(log_exporter).log_record.attributes == {
        "django.auth.login.result": "success",
        "django.auth.backend": "django.contrib.auth.backends.ModelBackend",
        "user.id": str(user.pk),
        "client.address": "203.0.113.7",
    }


@override_settings(OTEL_AUTH_EVENT_USER_ATTRIBUTES=True)
def test_failed_login_event_with_user_attributes(
    log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User
) -> None:
    log_exporter.clear()

    authenticate(request_, username=user.username, password="wrong")  # noqa: S106

    assert _event(log_exporter).log_record.attributes == {
        "django.auth.login.result": "failure",
        "client.address": "203.0.113.7",
    }


@override_settings(OTEL_AUTH_EVENT_USER_ATTRIBUTES=True)
def test_failed_login_event_without_request(log_exporter: InMemoryLogRecordExporter, user: User) -> None:
    log_exporter.clear()

    authenticate(username=user.username, password="wrong")  # noqa: S106

    assert _event(log_exporter).log_record.attributes == {"django.auth.login.result": "failure"}


def test_logout_event(log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User) -> None:
    request = _logged_in(request_, user)
    log_exporter.clear()

    logout(request)

    record = _event(log_exporter, "django.auth.logout").log_record
    assert record.severity_number is SeverityNumber.INFO
    assert record.body == "User logged out"
    assert record.attributes == {"django.auth.backend": "django.contrib.auth.backends.ModelBackend"}


@override_settings(OTEL_AUTH_EVENT_USER_ATTRIBUTES=True)
def test_logout_event_with_user_attributes(
    log_exporter: InMemoryLogRecordExporter, request_: HttpRequest, user: User
) -> None:
    request = _logged_in(request_, user)
    log_exporter.clear()

    logout(request)

    assert _event(log_exporter, "django.auth.logout").log_record.attributes == {
        "django.auth.backend": "django.contrib.auth.backends.ModelBackend",
        "user.id": str(user.pk),
        "client.address": "203.0.113.7",
    }


def test_anonymous_logout_emits_no_event(log_exporter: InMemoryLogRecordExporter, request_: HttpRequest) -> None:
    request_.user = AnonymousUser()
    log_exporter.clear()

    logout(request_)

    assert log_exporter.get_finished_logs() == ()
