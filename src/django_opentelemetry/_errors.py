"""Names of exception classes, for ``error.type`` and ``exception.type``."""

from __future__ import annotations


def class_path_type(class_path: str) -> str:
    """Return the type of the exception class at ``class_path``, without the module of built-in exceptions."""
    return class_path.removeprefix("builtins.")


def exception_type(exc: BaseException) -> str:
    """Return the type of ``exc``, as the OpenTelemetry SDK records it in ``exception.type``.

    It is the dotted path of the class, as ``django.core.management.base.CommandError``, or only the name of the
    class for built-in exceptions, as ``ValueError``.
    """
    return class_path_type(f"{type(exc).__module__}.{type(exc).__qualname__}")
