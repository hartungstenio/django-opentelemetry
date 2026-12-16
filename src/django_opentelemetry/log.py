"""Logging helpers."""

from __future__ import annotations

import copy
import logging
import sys
from contextvars import copy_context
from time import time_ns
from typing import TYPE_CHECKING, Any, TypeVar, overload

from django.db import transaction
from django.http import HttpRequest
from opentelemetry import logs
from opentelemetry.semconv.attributes.http_attributes import HTTP_REQUEST_METHOD, HTTP_RESPONSE_STATUS_CODE, HTTP_ROUTE
from opentelemetry.semconv.attributes.url_attributes import URL_PATH

from ._compat import LoggerAdapter, Never, override

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

    from opentelemetry.context import Context
    from opentelemetry.util.types import AnyValue, Attributes

_L = TypeVar("_L", bound="logging.Logger | logging.LoggerAdapter[Any]")


def _replace_request(record: logging.LogRecord) -> None:
    attributes = record.__dict__
    request = attributes.pop("request")

    if isinstance(request, HttpRequest):
        if request.method:
            attributes[HTTP_REQUEST_METHOD] = request.method
        attributes[URL_PATH] = request.path
        if request.resolver_match and request.resolver_match.route:
            attributes[HTTP_ROUTE] = request.resolver_match.route

    status_code = attributes.get("status_code")
    if isinstance(status_code, int):
        attributes[HTTP_RESPONSE_STATUS_CODE] = status_code


class RequestAttributesFilter(logging.Filter):
    """Replace the request Django attaches to log records with attributes that can be exported.

    Django logs to ``django.request``, ``django.server`` and ``django.security.*`` with the request
    in the ``request`` attribute of the record. Handlers that export every attribute of the record,
    as the OpenTelemetry one does, cannot export an object, and complain about it on every record.

    This filter removes ``request`` and records, following the semantic conventions for HTTP:

    - ``http.request.method`` and ``url.path``, when it is a Django request.
    - ``http.route``, when the request was resolved to a URL pattern.
    - ``http.response.status_code``, from the ``status_code`` attribute Django also attaches.

    The query string is never recorded.

    Attached to a logger, it changes the record for every handler that follows, so a handler that
    needs the request, as ``AdminEmailHandler`` does, no longer finds it. Attached to a handler it
    changes the record only for that handler, on Python 3.12 and later; on earlier versions the
    record itself is changed, for that handler and the ones that follow.
    """

    if sys.version_info >= (3, 12):

        @override
        def filter(self, record: logging.LogRecord) -> bool | logging.LogRecord:
            """Return a copy of the record without the request and with the attributes taken from it."""
            if not hasattr(record, "request"):
                return True

            record = copy.copy(record)
            _replace_request(record)
            return record

    else:

        @override
        def filter(self, record: logging.LogRecord) -> bool:
            """Take the request out of the record and put the attributes taken from it in its place."""
            if hasattr(record, "request"):
                _replace_request(record)
            return True


def _find_caller(logger: logging.Logger, stack_info: bool, stacklevel: int) -> tuple[str, int, str, str | None]:  # noqa: FBT001
    # Called by OnCommitLoggerAdapter.log only, so the frames to skip are the same as in Logger._log.
    if sys.version_info >= (3, 11):
        # Skips the frames of the logging module, then counts this one and the one of log.
        return logger.findCaller(stack_info, stacklevel + 2)
    # Starts at the caller of log. As in LoggerAdapter on 3.10, stacklevel also counts the frames of the
    # logging module, such as LoggerAdapter.info, which are skipped only after it.
    return logger.findCaller(stack_info, stacklevel)


def _on_commit(using: str | None, name: str, func: Callable[..., object], *args: object) -> None:
    # A function, not a partial: on an error, Django 5.2 logs the __qualname__ of the callback, named
    # after the method that registered it.
    def callback() -> None:
        func(*args)

    callback.__qualname__ = name
    transaction.on_commit(callback, using=using, robust=True)


_LOG_OPTIONS = frozenset({"exc_info", "extra", "stack_info", "stacklevel"})


def _base_logger(logger: logging.Logger | logging.LoggerAdapter[Any]) -> logging.Logger:
    while isinstance(logger, logging.LoggerAdapter):
        logger = logger.logger
    return logger


class OnCommitLoggerAdapter(LoggerAdapter[_L]):
    """Log only once the current transaction of the database ``using`` commits, the default one if it is ``None``.

    A rollback discards the record, so a transaction that fails, or is retried, logs nothing for the
    work it undid. Outside a transaction the record is logged right away.

    The record is made when it is logged, with the time and the code location of the call, and it is
    handled on commit in the context of the call, so it belongs to the span that was current then,
    not to the one current when the transaction commits.

    It wraps a logger or another adapter, such as one that adds an ``extra`` to every record. Only the
    ``process`` of the adapters it wraps is applied, as the record is made and handled here.

    An error raised while the record is handled on commit, by a filter for instance, is logged by Django
    instead of raised, so the other callbacks of the commit still run.

    As ``transaction.on_commit``, it must be called from synchronous code, and it raises
    ``TransactionManagementError`` when autocommit is off outside an atomic block.
    """

    def __init__(self, logger: _L, *, using: str | None = None) -> None:
        """Wrap ``logger``, a logger or another adapter, to log on the commits of the database ``using``."""
        super().__init__(logger)
        self.using = using

    @override
    def process(self, msg: object, kwargs: MutableMapping[str, Any]) -> tuple[object, MutableMapping[str, Any]]:
        """Apply the ``process`` of the adapters it wraps, from the outermost to the innermost."""
        logger: logging.Logger | logging.LoggerAdapter[Any] = self.logger
        while isinstance(logger, logging.LoggerAdapter):
            # The process of a wrapped OnCommitLoggerAdapter applies the adapters it wraps, which come next.
            if not isinstance(logger, OnCommitLoggerAdapter):
                msg, kwargs = logger.process(msg, kwargs)
            logger = logger.logger
        return msg, kwargs

    @override
    def log(self, level: int, msg: object, *args: object, **kwargs: object) -> None:
        """Make the record now and hand it to the logger when the transaction commits."""
        if not self.isEnabledFor(level):
            return
        msg, options = self.process(msg, kwargs)
        unexpected = options.keys() - _LOG_OPTIONS
        if unexpected:
            error = f"log() got unexpected keyword arguments: {', '.join(sorted(unexpected))}"
            raise TypeError(error)
        logger = _base_logger(self.logger)
        exc_info = options.get("exc_info")
        if isinstance(exc_info, BaseException):
            exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
        elif exc_info and not isinstance(exc_info, tuple):
            exc_info = sys.exc_info()
        pathname, lineno, func, sinfo = _find_caller(
            logger, bool(options.get("stack_info")), options.get("stacklevel", 1)
        )
        record = logger.makeRecord(
            logger.name,
            level,
            pathname,
            lineno,
            msg,
            args,
            exc_info,
            func,
            options.get("extra"),
            sinfo,
        )
        _on_commit(self.using, f"{type(self).__qualname__}.log", copy_context().run, logger.handle, record)


class OTelOnCommitLogger(logs.Logger):
    """OpenTelemetry logger that emits only once the current transaction of the database ``using`` commits.

    The default database is used when ``using`` is ``None``. A rollback discards the log record, and
    outside a transaction it is emitted right away. It takes the arguments of ``logs.get_logger`` and
    emits through the logger it returns.

    The record is made when it is emitted, so its timestamp, observed timestamp and context, and
    with it the span, are those of the call. A record given whole is emitted as it is.

    An error raised while the record is emitted on commit is logged by Django instead of raised, so
    the other callbacks of the commit still run. As ``transaction.on_commit``, it must be called from
    synchronous code, and it raises ``TransactionManagementError`` when autocommit is off outside an
    atomic block.
    """

    def __init__(  # noqa: PLR0913
        self,
        name: str,
        version: str | None = None,
        logger_provider: logs.LoggerProvider | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
        *,
        using: str | None = None,
    ) -> None:
        """Get the logger to emit through with ``logs.get_logger``, for the commits of the database ``using``."""
        super().__init__(name, version, schema_url, attributes)
        self.logger = logs.get_logger(name, version, logger_provider, schema_url, attributes)
        self.using = using

    @overload
    def emit(
        self,
        *,
        timestamp: int | None = None,
        observed_timestamp: int | None = None,
        context: Context | None = None,
        severity_number: logs.SeverityNumber | None = None,
        severity_text: str | None = None,
        body: AnyValue | None = None,
        attributes: Attributes = None,
        event_name: str | None = None,
        exception: BaseException | None = None,
        **_kwargs: Never,
    ) -> None: ...

    @overload
    def emit(self, record: logs.LogRecord, **_kwargs: Never) -> None: ...

    @override
    def emit(
        self,
        record: logs.LogRecord | None = None,
        *,
        timestamp: int | None = None,
        observed_timestamp: int | None = None,
        context: Context | None = None,
        severity_number: logs.SeverityNumber | None = None,
        severity_text: str | None = None,
        body: AnyValue | None = None,
        attributes: Attributes = None,
        event_name: str | None = None,
        exception: BaseException | None = None,
        **_kwargs: Never,
    ) -> None:
        """Make the record now and emit it when the transaction commits."""
        if record is None:
            record = logs.LogRecord(
                timestamp=time_ns() if timestamp is None else timestamp,
                observed_timestamp=observed_timestamp,
                context=context,
                severity_number=severity_number,
                severity_text=severity_text,
                body=body,
                attributes=attributes,
                event_name=event_name,
                exception=exception,
            )
        if not self.logger.enabled(
            context=record.context, severity_number=record.severity_number, event_name=record.event_name
        ):
            return
        _on_commit(self.using, f"{type(self).__qualname__}.emit", self.logger.emit, record)

    @override
    def enabled(
        self,
        *,
        context: Context | None = None,
        severity_number: logs.SeverityNumber | None = None,
        event_name: str | None = None,
        **_kwargs: Never,
    ) -> bool:
        """Whether the logger it emits through is enabled."""
        return self.logger.enabled(context=context, severity_number=severity_number, event_name=event_name)
