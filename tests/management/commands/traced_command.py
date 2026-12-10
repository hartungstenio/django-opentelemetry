from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError
from opentelemetry import trace

from django_opentelemetry._compat import override
from django_opentelemetry.commands import OTelCommandMixin

if TYPE_CHECKING:
    from argparse import ArgumentParser

    from opentelemetry.util.types import AttributeValue


class Command(OTelCommandMixin, BaseCommand):
    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--fail", choices=["command_error", "exception"])
        parser.add_argument("--exit", type=int)
        parser.add_argument("--label")

    @override
    def get_otel_span_attributes(self, **options: Any) -> dict[str, AttributeValue]:
        attributes = super().get_otel_span_attributes(**options)
        if label := options["label"]:
            attributes["label"] = label
        return attributes

    def handle(self, **options: str | int | None) -> str:
        trace.get_current_span().set_attribute("handled", value=True)

        if options["fail"] == "command_error":
            msg = "Failed on purpose"
            raise CommandError(msg, returncode=3)
        if options["fail"] == "exception":
            msg = "Failed on purpose"
            raise ValueError(msg)
        if options["exit"] is not None:
            sys.exit(options["exit"])

        return "done"
