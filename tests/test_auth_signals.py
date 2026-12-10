from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User

from .utils import get_data_point

if TYPE_CHECKING:
    from django.test import Client
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

pytestmark = pytest.mark.django_db


@pytest.fixture
def user() -> User:
    return User.objects.create_user(username="someone", password="correct")  # noqa: S106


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

    assert get_data_point(metric_reader, "django.auth.logouts", {}).value == 1
