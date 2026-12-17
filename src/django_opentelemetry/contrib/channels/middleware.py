"""Django Channels middleware for OpenTelemetry tracing."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from timeit import default_timer
from typing import TYPE_CHECKING, Any, Literal

from asgiref.typing import ASGI3Application  # noqa: TC002 - the channels extra declares asgiref for this import
from opentelemetry import metrics, trace
from opentelemetry.instrumentation.asgi import (
    OpenTelemetryMiddleware as OTelASGIMiddleware,
)
from opentelemetry.instrumentation.asgi import get_host_port_url_tuple
from opentelemetry.instrumentation.utils import is_http_instrumentation_enabled
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE
from opentelemetry.semconv.attributes.server_attributes import SERVER_ADDRESS, SERVER_PORT
from opentelemetry.semconv.attributes.url_attributes import URL_SCHEME

from django_opentelemetry._compat import override
from django_opentelemetry._errors import exception_type

if TYPE_CHECKING:
    from opentelemetry.instrumentation.asgi.types import (
        ClientRequestHook,
        ClientResponseHook,
        ServerRequestHook,
    )
    from opentelemetry.util.http import ExcludeList
    from opentelemetry.util.types import AttributeValue

Scope = MutableMapping[str, Any]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

WEBSOCKET_HANDSHAKE_OUTCOME = "websocket.handshake.outcome"
"""Whether the application accepted (``accepted``) or rejected (``rejected``) the WebSocket handshake."""

# Messages an application sends to refuse a WebSocket handshake: a close before the accept, answered with HTTP 403,
# or the HTTP response of the WebSocket Denial Response extension.
_REJECT_MESSAGE_TYPES = frozenset({"websocket.close", "websocket.http.response.start"})


def _filter_span_attributes(attributes: Mapping[str, AttributeValue]) -> dict[str, AttributeValue]:
    """Filter span attributes to use in metrics."""
    allowed_attributes = [
        "messaging.operation.name",
        "messaging.system.name",
        ERROR_TYPE,
        "messaging.consumer.group.name",
        "messaging.destination.name",
        "messaging.destination.subscription.name",
        "messaging.destination.template",
        SERVER_ADDRESS,
        "messaging.destination.partition.id",
        SERVER_PORT,
    ]
    return {key: value for key, value in attributes.items() if key in allowed_attributes}


class OpenTelemetryMiddleware(OTelASGIMiddleware):
    """Django Channels middleware for OpenTelemetry tracing."""

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        app: ASGI3Application,
        excluded_urls: ExcludeList | str | None = None,
        default_span_details: Callable[[Scope], tuple[str, dict[str, str]]] | None = None,
        server_request_hook: ServerRequestHook = None,
        client_request_hook: ClientRequestHook = None,
        client_response_hook: ClientResponseHook = None,
        tracer_provider: trace.TracerProvider | None = None,
        meter_provider: metrics.MeterProvider | None = None,
        tracer: trace.Tracer | None = None,
        meter: metrics.Meter | None = None,
        http_capture_headers_server_request: list[str] | None = None,
        http_capture_headers_server_response: list[str] | None = None,
        http_capture_headers_sanitize_fields: list[str] | None = None,
        exclude_spans: list[Literal["receive", "send"]] | None = None,
    ) -> None:
        """Initialize the OpenTelemetryMiddleware."""
        super().__init__(
            app,
            excluded_urls,
            default_span_details,
            server_request_hook,
            client_request_hook,
            client_response_hook,
            tracer_provider,
            meter_provider,
            tracer,
            meter,
            http_capture_headers_server_request,
            http_capture_headers_server_response,
            http_capture_headers_sanitize_fields,
            exclude_spans,
        )

        self.consumed_messages_counter = self.meter.create_counter(
            "messaging.client.consumed.messages",
            description="Number of messages that were delivered to the application.",
        )
        self.process_duration_histogram = self.meter.create_histogram(
            "messaging.process.duration",
            description="Duration of processing operation.",
            unit="s",
        )
        self.websocket_connections_counter = self.meter.create_counter(
            "websocket.server.connections",
            description="Number of WebSocket handshakes the application accepted or rejected.",
            unit="{connection}",
        )
        self.websocket_active_connections_counter = self.meter.create_up_down_counter(
            "websocket.server.active_connections",
            description="Number of accepted WebSocket connections that are open.",
            unit="{connection}",
        )
        self.websocket_connection_duration_histogram = self.meter.create_histogram(
            "websocket.server.connection.duration",
            description="Duration of accepted WebSocket connections, from the accept until the application returns.",
            unit="s",
        )

    @override
    async def __call__(
        self,
        scope: Scope,
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ) -> None:
        """ASGI application callable.

        Args:
            scope: An ASGI environment.
            receive: An awaitable callable yielding dictionaries
            send: An awaitable callable taking a single dictionary as argument.
        """
        if scope.get("type") == "websocket":
            return await self._call_websocket(scope, receive, send)
        if scope.get("type") != "channel":
            return await super().__call__(scope, receive, send)

        attributes = {
            "messaging.operation.name": "consume",
            "messaging.system.name": "django_channels",
            "messaging.destination.name": scope["channel"],
            "messaging.destination.temporary": True,
            "messaging.operation.type": "process",
        }
        start = default_timer()
        span = None
        try:
            with self.tracer.start_as_current_span(
                name=f"consume {scope['channel']}",
                kind=trace.SpanKind.CONSUMER,
                end_on_exit=False,
                attributes=attributes,
            ) as span:
                await super().__call__(scope, receive, send)
        finally:
            metric_attributes = _filter_span_attributes(attributes)
            self.consumed_messages_counter.add(1, metric_attributes)

            duration_s = default_timer() - start
            self.process_duration_histogram.record(duration_s, metric_attributes)

            if span and span.is_recording():
                span.end()

    async def _call_websocket(
        self,
        scope: Scope,
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Send,
    ) -> None:
        """Trace a WebSocket connection as the ASGI middleware does, and measure it with ``_WebSocketMeasurement``."""
        # opentelemetry-instrumentation-asgi has no type annotations.
        _, _, url = get_host_port_url_tuple(scope)  # type: ignore[no-untyped-call]
        if not is_http_instrumentation_enabled() or (self.excluded_urls and self.excluded_urls.url_disabled(url)):
            return await super().__call__(scope, receive, send)

        measurement = _WebSocketMeasurement(self, {URL_SCHEME: scope.get("scheme", "ws")}, receive, send)
        try:
            await super().__call__(scope, measurement.receive, measurement.send)
        except Exception as exc:
            measurement.fail(exc)
            raise
        else:
            measurement.returned()
        finally:
            measurement.close()


class _WebSocketMeasurement:
    """Measure the handshake and the duration of one WebSocket connection.

    The handshake is accepted when the application sends ``websocket.accept``, and rejected when it sends one of the
    ``_REJECT_MESSAGE_TYPES`` first, raises before accepting, or returns without answering, which the server refuses
    with HTTP 403. A connection the client drops before the application answers is neither.
    """

    def __init__(
        self,
        middleware: OpenTelemetryMiddleware,
        attributes: dict[str, AttributeValue],
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Send,
    ) -> None:
        self._middleware = middleware
        self._attributes = attributes
        self._duration_attributes = attributes
        self._receive = receive
        self._send = send
        self._handshake_done = False
        self._client_disconnected = False
        self._accepted_at: float | None = None

    async def receive(self) -> MutableMapping[str, Any]:
        """Receive a message, noting when the client disconnects."""
        message = await self._receive()
        if message["type"] == "websocket.disconnect":
            self._client_disconnected = True
        return message

    async def send(self, message: MutableMapping[str, Any]) -> None:
        """Send a message, counting the answer to the handshake."""
        if self._handshake_done:
            return await self._send(message)

        if message["type"] in _REJECT_MESSAGE_TYPES:
            self._count_handshake("rejected")
        elif message["type"] == "websocket.accept":
            # Not counted if the send fails: the client left before the accept reached it.
            self._handshake_done = True
            await self._send(message)
            self._accepted_at = default_timer()
            self._count_handshake("accepted")
            self._middleware.websocket_active_connections_counter.add(1, self._attributes)
            return None
        return await self._send(message)

    def fail(self, exc: Exception) -> None:
        """Record that the application raised ``exc``."""
        error_attributes = {**self._attributes, ERROR_TYPE: exception_type(exc)}
        if not self._handshake_done:
            self._count_handshake("rejected", error_attributes)
        self._duration_attributes = error_attributes

    def returned(self) -> None:
        """Record that the application returned, refusing the handshake if it never answered."""
        if not self._handshake_done and not self._client_disconnected:
            self._count_handshake("rejected")

    def close(self) -> None:
        """Record the end of an accepted connection."""
        if self._accepted_at is not None:
            self._middleware.websocket_active_connections_counter.add(-1, self._attributes)
            self._middleware.websocket_connection_duration_histogram.record(
                default_timer() - self._accepted_at, self._duration_attributes
            )

    def _count_handshake(self, outcome: str, attributes: Mapping[str, AttributeValue] | None = None) -> None:
        self._handshake_done = True
        self._middleware.websocket_connections_counter.add(
            1, {**(attributes or self._attributes), WEBSOCKET_HANDSHAKE_OUTCOME: outcome}
        )
