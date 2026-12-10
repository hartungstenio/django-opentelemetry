from __future__ import annotations

from django.core.management.commands import migrate

from django_opentelemetry.commands import OTelCommandMixin, OTelMigrateMixin


class Command(OTelCommandMixin, OTelMigrateMixin, migrate.Command):
    pass
