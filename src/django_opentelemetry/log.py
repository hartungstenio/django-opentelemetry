"""Logging helpers."""

from __future__ import annotations

import copy
import logging
import sys

from django.http import HttpRequest
from opentelemetry.semconv.attributes.http_attributes import HTTP_REQUEST_METHOD, HTTP_RESPONSE_STATUS_CODE, HTTP_ROUTE
from opentelemetry.semconv.attributes.url_attributes import URL_PATH

from ._compat import override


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
