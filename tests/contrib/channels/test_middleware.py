from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest
from asgiref.testing import ApplicationCommunicator
from opentelemetry import metrics, trace

from django_opentelemetry.contrib.channels.middleware import OpenTelemetryMiddleware
from tests.utils import get_data_point

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping

    from asgiref.typing import ASGIReceiveCallable, ASGISendCallable, Scope
    from opentelemetry.sdk.metrics._internal.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

tracer = trace.get_tracer(__name__)
meter = metrics.get_meter(__name__)

WS = {"url.scheme": "ws"}
ACCEPTED = {**WS, "websocket.handshake.outcome": "accepted"}
REJECTED = {**WS, "websocket.handshake.outcome": "rejected"}


def websocket_scope(path: str = "/ws/") -> dict[str, Any]:
    return {"type": "websocket", "path": path, "scheme": "ws", "headers": [], "server": ("testserver", 80)}


def metric_value(metric_reader: InMemoryMetricReader, name: str, attributes: Mapping[str, Any]) -> float:
    """Return the sum, or the count of a histogram, of ``name`` with ``attributes``, or 0 when it was not recorded."""
    try:
        data_point = get_data_point(metric_reader, name, attributes)
    except AssertionError:
        return 0
    return data_point.count if hasattr(data_point, "count") else data_point.value


def snapshot(metric_reader: InMemoryMetricReader) -> dict[str, float]:
    return {
        "accepted": metric_value(metric_reader, "websocket.server.connections", ACCEPTED),
        "rejected": metric_value(metric_reader, "websocket.server.connections", REJECTED),
        "active": metric_value(metric_reader, "websocket.server.active_connections", WS),
        "duration": metric_value(metric_reader, "websocket.server.connection.duration", WS),
    }


@pytest.mark.asyncio
class TestOpenTelemetryMiddleware:
    async def test_middleware_http(self, span_exporter: InMemorySpanExporter) -> None:
        span_exporter.clear()
        app = mock.AsyncMock()
        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        scope = {"type": "http", "method": "GET", "path": "/test/"}
        communicator = ApplicationCommunicator(middleware, scope)

        await communicator.send_input({"type": "http.request", "body": b""})
        await communicator.wait()

        spans = span_exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "GET /test/"
        assert span.attributes is not None
        assert span.attributes["http.method"] == "GET"
        assert span.attributes["http.target"] == "/test/"

    async def test_middleware_channel(
        self, metric_reader: InMemoryMetricReader, span_exporter: InMemorySpanExporter
    ) -> None:
        span_exporter.clear()
        app = mock.AsyncMock()
        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        scope = {"type": "channel", "channel": "my_channel"}
        communicator = ApplicationCommunicator(middleware, scope)

        await communicator.send_input({"data": "test"})
        await communicator.wait()

        spans = span_exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "consume my_channel"
        assert span.attributes is not None
        assert span.attributes["messaging.operation.name"] == "consume"
        assert span.attributes["messaging.system.name"] == "django_channels"
        assert span.attributes["messaging.destination.name"] == "my_channel"
        assert span.attributes["messaging.destination.temporary"] is True
        assert span.attributes["messaging.operation.type"] == "process"

        metrics_list = metric_reader.get_metrics_data()
        consumed_messages_found = False
        process_duration_found = False
        assert len(metrics_list.resource_metrics) > 0
        for resource_metric in metrics_list.resource_metrics:
            assert len(resource_metric.scope_metrics) > 0

            for scope_metric in resource_metric.scope_metrics:
                for metric in scope_metric.metrics:
                    if metric.name == "messaging.client.consumed.messages":
                        consumed_messages_found = True
                        for data_point in metric.data.data_points:
                            assert data_point.value >= 1
                    if metric.name == "messaging.process.duration":
                        for data_point in metric.data.data_points:
                            process_duration_found = True
                            assert data_point.count >= 1

        assert consumed_messages_found, "Consumed messages metric not found"
        assert process_duration_found, "Process duration metric not found"

    async def test_middleware_websocket_accepted(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send({"type": "websocket.accept"})
            await receive()

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        assert await communicator.receive_output() == {"type": "websocket.accept"}
        during = snapshot(metric_reader)
        await communicator.send_input({"type": "websocket.disconnect", "code": 1000})
        await communicator.wait()
        after = snapshot(metric_reader)

        assert during["accepted"] == before["accepted"] + 1
        assert during["active"] == before["active"] + 1
        assert during["duration"] == before["duration"]
        assert after["accepted"] == before["accepted"] + 1
        assert after["rejected"] == before["rejected"]
        assert after["active"] == before["active"]
        assert after["duration"] == before["duration"] + 1

    @pytest.mark.parametrize(
        "message",
        [
            {"type": "websocket.close", "code": 4401},
            {"type": "websocket.http.response.start", "status": 403, "headers": []},
        ],
    )
    async def test_middleware_websocket_rejected(
        self, metric_reader: InMemoryMetricReader, message: dict[str, Any]
    ) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send(message)

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        await communicator.wait()
        after = snapshot(metric_reader)

        assert after["rejected"] == before["rejected"] + 1
        assert after["accepted"] == before["accepted"]
        assert after["active"] == before["active"]
        assert after["duration"] == before["duration"]

    async def test_middleware_websocket_error_before_accept(self, metric_reader: InMemoryMetricReader) -> None:
        rejected_with_error = {**REJECTED, "error.type": "ValueError"}
        before = snapshot(metric_reader)
        rejected_with_error_before = metric_value(metric_reader, "websocket.server.connections", rejected_with_error)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, _send: ASGISendCallable) -> None:
            await receive()
            raise ValueError

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        with pytest.raises(ValueError):  # noqa: PT011
            await communicator.wait()

        assert metric_value(metric_reader, "websocket.server.connections", rejected_with_error) == (
            rejected_with_error_before + 1
        )
        assert snapshot(metric_reader) == before

    async def test_middleware_websocket_returned_without_answer(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, _send: ASGISendCallable) -> None:
            await receive()

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        await communicator.wait()

        assert snapshot(metric_reader) == {**before, "rejected": before["rejected"] + 1}

    async def test_middleware_websocket_accept_not_delivered(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send({"type": "websocket.accept"})

        async def closed_send(_message: MutableMapping[str, Any]) -> None:
            raise OSError

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        receive_queue: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()
        await receive_queue.put({"type": "websocket.connect"})

        with pytest.raises(OSError):  # noqa: PT011
            await middleware(websocket_scope(), receive_queue.get, closed_send)

        assert snapshot(metric_reader) == before

    async def test_middleware_websocket_cancelled_after_accept(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send({"type": "websocket.accept"})
            await receive()

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        await communicator.receive_output()
        communicator.future.cancel()
        with pytest.raises(asyncio.CancelledError):
            await communicator.future

        after = snapshot(metric_reader)
        assert after["accepted"] == before["accepted"] + 1
        assert after["active"] == before["active"]
        assert after["duration"] == before["duration"] + 1

    async def test_middleware_websocket_error_after_accept(self, metric_reader: InMemoryMetricReader) -> None:
        with_error = {**WS, "error.type": "ValueError"}
        before = snapshot(metric_reader)
        duration_before = metric_value(metric_reader, "websocket.server.connection.duration", with_error)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send({"type": "websocket.accept"})
            raise ValueError

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        with pytest.raises(ValueError):  # noqa: PT011
            await communicator.wait()
        after = snapshot(metric_reader)

        assert after["accepted"] == before["accepted"] + 1
        assert after["rejected"] == before["rejected"]
        assert after["active"] == before["active"]
        assert metric_value(metric_reader, "websocket.server.connection.duration", with_error) == duration_before + 1

    async def test_middleware_websocket_client_gone_before_answer(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, _send: ASGISendCallable) -> None:
            await receive()
            await receive()

        middleware = OpenTelemetryMiddleware(app, tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope())

        await communicator.send_input({"type": "websocket.connect"})
        await communicator.send_input({"type": "websocket.disconnect", "code": 1006})
        await communicator.wait()

        assert snapshot(metric_reader) == before

    async def test_middleware_websocket_excluded_url(self, metric_reader: InMemoryMetricReader) -> None:
        before = snapshot(metric_reader)

        async def app(_scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
            await receive()
            await send({"type": "websocket.accept"})
            await receive()

        middleware = OpenTelemetryMiddleware(app, excluded_urls="/health/", tracer=tracer, meter=meter)
        communicator = ApplicationCommunicator(middleware, websocket_scope("/health/"))

        await communicator.send_input({"type": "websocket.connect"})
        await communicator.receive_output()
        await communicator.send_input({"type": "websocket.disconnect", "code": 1000})
        await communicator.wait()

        assert snapshot(metric_reader) == before
