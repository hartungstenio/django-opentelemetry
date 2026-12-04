# django-opentelemetry

[![PyPI - Version](https://img.shields.io/pypi/v/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)

-----

## Table of Contents

- [Installation](#installation)
- [Task metrics](#task-metrics)
- [Authentication metrics](#authentication-metrics)
- [Management commands](#management-commands)
- [License](#license)

## Installation

```console
pip install django-opentelemetry
```

## Task metrics

With `django_opentelemetry` in `INSTALLED_APPS`, the tasks of Django's task framework (and of the `django-tasks` backport) are measured, following the semantic conventions for messaging where one exists:

| Metric | Type | Description |
|---|---|---|
| `messaging.client.sent.messages` | Counter | Enqueued tasks. |
| `messaging.client.consumed.messages` | Counter | Tasks that finished running, with `error.type` when they failed. |
| `messaging.process.duration` | Histogram (s) | How long tasks ran, with `error.type` when they failed. |
| `django.tasks.queue.duration` | Histogram (s) | How long tasks waited in the queue before they started running. |
| `django.tasks.pending` | UpDownCounter | Tasks waiting to run. |
| `django.tasks.running` | UpDownCounter | Tasks currently running. |

Every metric has the attributes `messaging.system.name` (`django_tasks`), `messaging.destination.name` (the queue), `messaging.operation.name`, `django.tasks.backend` (the alias of the backend) and `django.tasks.task.name` (the dotted path of the task function).

Set `OTEL_TASK_METRICS = False` to turn the task metrics off.

## Authentication metrics

With `django_opentelemetry` in `INSTALLED_APPS`, the logins and logouts announced by the signals of `django.contrib.auth` are counted:

| Metric | Type | Description |
|---|---|---|
| `django.auth.logins` | Counter | Login attempts. `django.auth.login.result` is `success` or `failure`; successful logins also have `django.auth.backend`, the dotted path of the backend that accepted the user. |
| `django.auth.logouts` | Counter | Logouts. |

Only what goes through `django.contrib.auth.authenticate()`, `login()` and `logout()` is counted. Authentication that does not use them, as most token authentication of API frameworks, is not.

Usernames and other credentials are never recorded.

Set `OTEL_AUTH_METRICS = False` to turn the authentication metrics off.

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
