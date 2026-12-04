# django-opentelemetry

[![PyPI - Version](https://img.shields.io/pypi/v/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)

-----

## Table of Contents

- [Installation](#installation)
- [Task metrics](#task-metrics)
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

## License

`django-opentelemetry` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
