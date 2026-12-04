# django-opentelemetry

[![PyPI - Version](https://img.shields.io/pypi/v/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)

-----

## Table of Contents

- [Installation](#installation)
- [Management commands](#management-commands)
- [License](#license)

## Installation

```console
pip install django-opentelemetry
```

## Management commands

Add `OTelCommandMixin` to a management command to run it inside a span named after the command:

```python
from django.core.management.base import BaseCommand
from django_opentelemetry.commands import OTelCommandMixin
from opentelemetry import trace


class Command(OTelCommandMixin, BaseCommand):
    def handle(self, **options):
        deleted = ...
        trace.get_current_span().set_attribute("rows.deleted", deleted)
```

The span follows the semantic conventions for CLI programs: it records `process.command_args`, `process.executable.name`, `process.exit.code` and `process.pid`, plus `error.type` when the command fails. A command fails when it raises an exception or exits with a non-zero code.

Override `get_otel_span_attributes` to change the attributes the span starts with. It receives the options the command was called with:

```python
class Command(OTelCommandMixin, BaseCommand):
    def get_otel_span_attributes(self, **options):
        attributes = super().get_otel_span_attributes(**options)
        attributes["dry_run"] = options["dry_run"]
        return attributes
```

Tracing is opt-in. Do not add the mixin to long-running commands, such as servers and workers: their span would never end and would become the parent of everything they do.

## License

`django-opentelemetry` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
