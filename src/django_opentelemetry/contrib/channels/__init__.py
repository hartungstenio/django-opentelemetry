"""Django Channels integration for OpenTelemetry."""

from __future__ import annotations

from .middleware import OpenTelemetryMiddleware

__all__ = [
    "OpenTelemetryMiddleware",
]
