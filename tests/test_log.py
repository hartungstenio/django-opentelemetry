from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING

import pytest
from django.urls import resolve

from django_opentelemetry.log import RequestAttributesFilter

if TYPE_CHECKING:
    from django.test import RequestFactory


def make_record(**extra: object) -> logging.LogRecord:
    return logging.getLogger("django.request").makeRecord(
        "django.request",
        logging.WARNING,
        __file__,
        1,
        "Not Found: %s",
        ("/missing/",),
        None,
        extra=extra,
    )


def apply(record: logging.LogRecord) -> logging.LogRecord:
    result = RequestAttributesFilter().filter(record)
    return result if isinstance(result, logging.LogRecord) else record


class TestRequestAttributesFilter:
    def test_filter_replaces_request_with_attributes(self, rf: RequestFactory) -> None:
        request = rf.post("/missing/?token=secret")
        record = make_record(request=request, status_code=404)

        attributes = vars(apply(record))

        assert "request" not in attributes
        assert attributes["http.request.method"] == "POST"
        assert attributes["url.path"] == "/missing/"
        assert attributes["http.response.status_code"] == 404  # noqa: PLR2004
        assert "http.route" not in attributes
        assert "secret" not in str(attributes)

    def test_filter_records_route_of_resolved_request(self, rf: RequestFactory) -> None:
        request = rf.get("/admin/login/")
        request.resolver_match = resolve("/admin/login/")
        record = make_record(request=request, status_code=403)

        attributes = vars(apply(record))

        assert attributes["http.route"] == "admin/login/"

    def test_filter_removes_request_that_is_not_a_django_request(self) -> None:
        record = make_record(request=object(), status_code=500)

        attributes = vars(apply(record))

        assert "request" not in attributes
        assert "url.path" not in attributes
        assert attributes["http.response.status_code"] == 500  # noqa: PLR2004

    def test_filter_keeps_record_without_request(self) -> None:
        record = make_record(status_code=404)

        assert RequestAttributesFilter().filter(record) is True
        assert "http.response.status_code" not in vars(record)

    @pytest.mark.skipif(sys.version_info < (3, 12), reason="Filters can only replace records on Python 3.12+")
    def test_filter_does_not_change_the_original_record(self, rf: RequestFactory) -> None:
        request = rf.get("/missing/")
        record = make_record(request=request, status_code=404)

        result = RequestAttributesFilter().filter(record)

        assert result is not record
        assert vars(record)["request"] is request
        assert "url.path" not in vars(record)

    def test_filter_on_logger_changes_the_record_for_its_handlers(self, rf: RequestFactory) -> None:
        records: list[logging.LogRecord] = []
        handler = logging.Handler()
        handler.emit = records.append  # type: ignore[method-assign]
        logger = logging.getLogger("tests.request_attributes_filter")
        logger.propagate = False
        logger.addFilter(RequestAttributesFilter())
        logger.addHandler(handler)

        logger.warning("Not Found", extra={"request": rf.get("/missing/"), "status_code": 404})

        (record,) = records
        assert "request" not in vars(record)
        assert vars(record)["url.path"] == "/missing/"
