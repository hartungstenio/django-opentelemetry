from __future__ import annotations

import logging
import sys
import time
from typing import TYPE_CHECKING, Any

import pytest
from django.db import transaction
from django.db.transaction import TransactionManagementError
from django.urls import resolve
from opentelemetry import logs, trace

from django_opentelemetry._compat import LoggerAdapter, override
from django_opentelemetry.log import OnCommitLoggerAdapter, OTelOnCommitLogger, RequestAttributesFilter

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from django.test import RequestFactory
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from pytest_django import DjangoCaptureOnCommitCallbacks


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


def log_shipped(adapter: OnCommitLoggerAdapter[logging.Logger]) -> None:
    adapter.info("Order shipped", stacklevel=2)


@pytest.mark.django_db
class TestOnCommitLoggerAdapter:
    logger_name = "tests.on_commit"

    @pytest.fixture
    def adapter(self) -> OnCommitLoggerAdapter[logging.Logger]:
        return OnCommitLoggerAdapter(logging.getLogger(self.logger_name))

    def test_log_logs_once_the_transaction_commits(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.info("Order %s shipped", 7)
            assert caplog.records == []

        (record,) = caplog.records
        assert record.name == self.logger_name
        assert record.levelno == logging.INFO
        assert record.getMessage() == "Order 7 shipped"
        assert record.pathname == __file__
        assert record.funcName == "test_log_logs_once_the_transaction_commits"

    def test_log_applies_the_process_of_the_wrapped_adapters(
        self,
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        inner = logging.LoggerAdapter(logging.getLogger(self.logger_name), {"order.id": 7})
        adapter = OnCommitLoggerAdapter(logging.LoggerAdapter(inner, {"order.carrier": "acme"}))
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.info("Order shipped")
            assert caplog.records == []

        (record,) = caplog.records
        assert record.name == self.logger_name
        assert record.funcName == "test_log_applies_the_process_of_the_wrapped_adapters"
        # The stdlib adapters replace the extra they get, so the innermost one wins.
        assert vars(record)["order.id"] == 7  # noqa: PLR2004
        assert "order.carrier" not in vars(record)

    def test_log_applies_the_wrapped_adapters_once_through_a_nested_adapter(
        self,
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        class PrefixAdapter(LoggerAdapter[logging.Logger]):
            @override
            def process(self, msg: Any, kwargs: MutableMapping[str, Any]) -> tuple[Any, MutableMapping[str, Any]]:
                return f"[order] {msg}", kwargs

        adapter = OnCommitLoggerAdapter(OnCommitLoggerAdapter(PrefixAdapter(logging.getLogger(self.logger_name))))
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.info("shipped")

        (record,) = caplog.records
        assert record.getMessage() == "[order] shipped"

    def test_log_rejects_unexpected_keyword_arguments(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with (
            caplog.at_level(logging.INFO, logger=self.logger_name),
            django_capture_on_commit_callbacks() as callbacks,
            pytest.raises(TypeError, match="exc_inf"),
        ):
            adapter.info("Order shipped", exc_inf=True)

        assert callbacks == []

    def test_log_keeps_the_time_of_the_call(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks() as callbacks:
            adapter.info("Order shipped")
            called_at = time.time()  # after makeRecord, before commit

        time.sleep(0.01)
        for callback in callbacks:
            callback()

        (record,) = caplog.records
        assert record.created <= called_at

    def test_log_finds_the_caller_of_log(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.log(logging.INFO, "Order shipped")

        (record,) = caplog.records
        assert record.funcName == "test_log_finds_the_caller_of_log"

    @pytest.mark.skipif(sys.version_info < (3, 11), reason="LoggerAdapter counts logging frames on Python 3.10")
    def test_log_honors_stacklevel(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            log_shipped(adapter)

        (record,) = caplog.records
        assert record.funcName == "test_log_honors_stacklevel"

    def test_log_keeps_the_exception_being_handled(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        error = ValueError("out of stock")
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            try:
                raise error
            except ValueError:
                adapter.exception("Order not shipped")

        (record,) = caplog.records
        assert record.exc_info is not None
        assert record.exc_info[1] is error

    def test_log_takes_the_exception_given_as_exc_info(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        error = ValueError("out of stock")
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.error("Order not shipped", exc_info=error)

        (record,) = caplog.records
        assert record.exc_info == (ValueError, error, error.__traceback__)

    def test_log_records_the_stack_of_the_call(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name), django_capture_on_commit_callbacks(execute=True):
            adapter.info("Order shipped", stack_info=True)

        (record,) = caplog.records
        assert record.stack_info is not None
        assert "test_log_records_the_stack_of_the_call" in record.stack_info.splitlines()[-2]

    def test_log_handles_the_record_in_the_context_of_the_call(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        span_exporter: InMemorySpanExporter,  # noqa: ARG002
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        spans: list[trace.Span] = []

        class SpanHandler(logging.Handler):
            @override
            def emit(self, record: logging.LogRecord) -> None:
                spans.append(trace.get_current_span())

        handler = SpanHandler()
        logger = logging.getLogger(self.logger_name)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            with django_capture_on_commit_callbacks(execute=True):
                with trace.get_tracer(__name__).start_as_current_span("ship") as span:
                    adapter.info("Order shipped")
                assert spans == []
        finally:
            logger.removeHandler(handler)
            logger.setLevel(logging.NOTSET)

        assert spans == [span]

    def test_log_logs_nothing_when_the_transaction_rolls_back(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with (
            caplog.at_level(logging.INFO, logger=self.logger_name),
            django_capture_on_commit_callbacks(execute=True),
            transaction.atomic(),
        ):
            adapter.info("Order shipped")
            transaction.set_rollback(True)

        assert caplog.records == []

    def test_log_skips_disabled_levels(
        self,
        adapter: OnCommitLoggerAdapter[logging.Logger],
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with (
            caplog.at_level(logging.WARNING, logger=self.logger_name),
            django_capture_on_commit_callbacks() as callbacks,
        ):
            adapter.info("Order shipped")

        assert callbacks == []

    @pytest.mark.django_db(databases=["default", "other"])
    def test_log_waits_for_the_transaction_of_the_database_using(
        self,
        caplog: pytest.LogCaptureFixture,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        adapter = OnCommitLoggerAdapter(logging.getLogger(self.logger_name), using="other")
        with (
            caplog.at_level(logging.INFO, logger=self.logger_name),
            django_capture_on_commit_callbacks() as default_callbacks,
            django_capture_on_commit_callbacks(using="other", execute=True),
        ):
            adapter.info("Order shipped")
            assert caplog.records == []

        assert default_callbacks == []
        (record,) = caplog.records
        assert record.getMessage() == "Order shipped"

    @pytest.mark.django_db(transaction=True)
    def test_log_does_not_stop_the_other_callbacks_when_handling_fails(
        self, adapter: OnCommitLoggerAdapter[logging.Logger]
    ) -> None:
        class FailingFilter(logging.Filter):
            @override
            def filter(self, record: logging.LogRecord) -> bool:
                raise RuntimeError

        called: list[bool] = []
        logger = logging.getLogger(self.logger_name)
        log_filter = FailingFilter()
        logger.addFilter(log_filter)
        logger.setLevel(logging.INFO)
        try:
            with transaction.atomic():
                adapter.info("Order shipped")
                transaction.on_commit(lambda: called.append(True))
        finally:
            logger.removeFilter(log_filter)
            logger.setLevel(logging.NOTSET)

        assert called == [True]

    @pytest.mark.django_db(transaction=True)
    def test_log_raises_when_autocommit_is_off(self, adapter: OnCommitLoggerAdapter[logging.Logger]) -> None:
        transaction.set_autocommit(False)
        try:
            with pytest.raises(TransactionManagementError):
                adapter.warning("Order shipped")
        finally:
            transaction.rollback()
            transaction.set_autocommit(True)

    @pytest.mark.django_db(transaction=True)
    def test_log_logs_right_away_outside_a_transaction(
        self, adapter: OnCommitLoggerAdapter[logging.Logger], caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger=self.logger_name):
            adapter.info("Order shipped")

            (record,) = caplog.records

        assert record.getMessage() == "Order shipped"


@pytest.mark.django_db
class TestOTelOnCommitLogger:
    @pytest.fixture
    def logger(self, log_exporter: InMemoryLogRecordExporter) -> OTelOnCommitLogger:
        log_exporter.clear()
        return OTelOnCommitLogger("tests.on_commit")

    def test_emit_emits_once_the_transaction_commits(
        self,
        logger: OTelOnCommitLogger,
        log_exporter: InMemoryLogRecordExporter,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with django_capture_on_commit_callbacks() as callbacks:
            logger.emit(
                event_name="order.shipped", severity_number=logs.SeverityNumber.INFO, attributes={"order.id": 7}
            )
            called_at = time.time_ns()

        assert log_exporter.get_finished_logs() == ()
        for callback in callbacks:
            callback()

        (log,) = log_exporter.get_finished_logs()
        record = log.log_record
        assert record.event_name == "order.shipped"
        assert record.severity_number is logs.SeverityNumber.INFO
        assert record.attributes == {"order.id": 7}
        assert record.timestamp is not None
        assert record.timestamp <= called_at
        assert record.observed_timestamp <= called_at

    def test_emit_keeps_the_span_of_the_call(
        self,
        logger: OTelOnCommitLogger,
        log_exporter: InMemoryLogRecordExporter,
        span_exporter: InMemorySpanExporter,  # noqa: ARG002
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            with trace.get_tracer(__name__).start_as_current_span("ship") as span:
                logger.emit(event_name="order.shipped")
            assert log_exporter.get_finished_logs() == ()

        (log,) = log_exporter.get_finished_logs()
        assert log.log_record.span_id == span.get_span_context().span_id
        assert log.log_record.trace_id == span.get_span_context().trace_id

    def test_emit_keeps_the_exception(
        self,
        logger: OTelOnCommitLogger,
        log_exporter: InMemoryLogRecordExporter,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        error = ValueError("out of stock")
        with django_capture_on_commit_callbacks(execute=True):
            logger.emit(event_name="order.failed", exception=error)

        (log,) = log_exporter.get_finished_logs()
        assert log.log_record.attributes is not None
        assert log.log_record.attributes["exception.type"] == "ValueError"

    def test_emit_emits_a_record_given_whole(
        self,
        logger: OTelOnCommitLogger,
        log_exporter: InMemoryLogRecordExporter,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            logger.emit(logs.LogRecord(timestamp=1, event_name="order.shipped"))

        (log,) = log_exporter.get_finished_logs()
        assert log.log_record.timestamp == 1
        assert log.log_record.event_name == "order.shipped"

    def test_emit_emits_nothing_when_the_transaction_rolls_back(
        self,
        logger: OTelOnCommitLogger,
        log_exporter: InMemoryLogRecordExporter,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
            logger.emit(event_name="order.shipped")
            transaction.set_rollback(True)

        assert log_exporter.get_finished_logs() == ()

    def test_emit_skips_a_disabled_logger(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        logger = OTelOnCommitLogger("tests.on_commit", logger_provider=logs.NoOpLoggerProvider())
        with django_capture_on_commit_callbacks() as callbacks:
            logger.emit(event_name="order.shipped")

        assert not logger.enabled()
        assert callbacks == []

    @pytest.mark.django_db(databases=["default", "other"])
    def test_emit_waits_for_the_transaction_of_the_database_using(
        self,
        log_exporter: InMemoryLogRecordExporter,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        log_exporter.clear()
        logger = OTelOnCommitLogger("tests.on_commit", using="other")
        with (
            django_capture_on_commit_callbacks() as default_callbacks,
            django_capture_on_commit_callbacks(using="other", execute=True),
        ):
            logger.emit(event_name="order.shipped")
            assert log_exporter.get_finished_logs() == ()

        assert default_callbacks == []
        assert len(log_exporter.get_finished_logs()) == 1

    @pytest.mark.django_db(transaction=True)
    def test_emit_emits_right_away_outside_a_transaction(
        self, logger: OTelOnCommitLogger, log_exporter: InMemoryLogRecordExporter
    ) -> None:
        logger.emit(event_name="order.shipped")

        assert len(log_exporter.get_finished_logs()) == 1

    @pytest.mark.django_db(transaction=True)
    def test_emit_does_not_stop_the_other_callbacks_when_emitting_fails(
        self, logger: OTelOnCommitLogger, caplog: pytest.LogCaptureFixture
    ) -> None:
        class FailingLogger(logs.NoOpLogger):
            @override
            def emit(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError

            @override
            def enabled(self, **kwargs: Any) -> bool:
                return True

        logger.logger = FailingLogger("tests.on_commit")
        called: list[bool] = []
        with caplog.at_level(logging.ERROR, logger="django.db.backends.base"), transaction.atomic():
            logger.emit(event_name="order.shipped")
            transaction.on_commit(lambda: called.append(True))

        assert called == [True]
        assert "OTelOnCommitLogger.emit" in caplog.text

    @pytest.mark.django_db(transaction=True)
    def test_emit_raises_when_autocommit_is_off(self, logger: OTelOnCommitLogger) -> None:
        transaction.set_autocommit(False)
        try:
            with pytest.raises(TransactionManagementError):
                logger.emit(event_name="order.shipped")
        finally:
            transaction.rollback()
            transaction.set_autocommit(True)
