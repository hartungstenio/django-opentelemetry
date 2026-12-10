from __future__ import annotations

import pytest
from django.core.management import CommandError

from django_opentelemetry._errors import class_path_type, exception_type


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ValueError(), "ValueError"),
        (CommandError(), "django.core.management.base.CommandError"),
    ],
)
def test_exception_type(exc: BaseException, expected: str) -> None:
    assert exception_type(exc) == expected


@pytest.mark.parametrize(
    ("class_path", "expected"),
    [
        ("builtins.RuntimeError", "RuntimeError"),
        ("myapp.tasks.builtins.Error", "myapp.tasks.builtins.Error"),
    ],
)
def test_class_path_type(class_path: str, expected: str) -> None:
    assert class_path_type(class_path) == expected
