---
name: django-opentelemetry
description: Official django-opentelemetry usage guidance. Use when integrating or troubleshooting django-opentelemetry in a Django project, including task, authentication, migration, model and e-mail metrics and events, tracing management commands and migrations, storing trace context in models, request logs, and Django Channels.
---

# django-opentelemetry

Official django-opentelemetry skill for using the library's current APIs and
conventions in Django projects.

Use this skill when changing a Django application where `django-opentelemetry`
is already installed. It describes consumer-side integration and usage; do not
modify the django-opentelemetry library itself unless the user asks to change
the library.

## Quick Reference

- Install `django-opentelemetry`, with the `channels` or `tasks` extra when
  needed; see [Install](#install).
- Add `"django_opentelemetry"` to `INSTALLED_APPS` and configure the
  OpenTelemetry SDK providers; see [Set up](#set-up).
- Every setting is optional; see [Settings](#settings).
- Task, authentication and migration metrics and events are automatic; turn
  them off with `OTEL_TASK_METRICS`, `OTEL_AUTH_METRICS` and
  `OTEL_MIGRATION_METRICS`.
- Model metrics are opt-in per model, registered in an app's `otel_metrics.py`
  like the admin; see [Model metrics](#model-metrics).
- Trace management commands with `OTelCommandMixin`, migrations with
  `OTelMigrateMixin` and e-mail with `OTelEmailBackendMixin`; see
  [Opt-in instrumentation](#opt-in-instrumentation).
- Store a span context in a model with `TraceParentField`; see
  [Trace context in models](#trace-context-in-models).
- Add `RequestAttributesFilter` to Django's request loggers before exporting
  logs; see [Request logs](#request-logs).
- Log events of work done in a transaction through `OnCommitLoggerAdapter`;
  see [Logging on commit](#logging-on-commit).

## Install

```console
pip install django-opentelemetry
pip install "django-opentelemetry[channels]"   # Django Channels middleware
pip install "django-opentelemetry[tasks]"      # django-tasks backport, before Django 6.0
```

Django 5.2 or later is required. Task metrics work with Django's own task
framework on Django 6.0 and later, and with the `django-tasks` backport
wherever it is installed.

## Set up

1. Add `"django_opentelemetry"` to `INSTALLED_APPS`.
2. The library depends only on `opentelemetry-api`: it emits through the
   global tracer, meter and logger providers and never configures them. Unless
   the project already does, install the SDK and an exporter (for example
   `opentelemetry-sdk` and `opentelemetry-exporter-otlp`) and set the
   providers up at startup, or run the process under
   `opentelemetry-instrument`. Without providers, everything is a no-op.
3. Events are OpenTelemetry log records, so they need a logger provider as
   well as the meter and tracer providers.
4. Short-lived processes, such as `migrate` and other management commands,
   must shut the providers down (or force a flush) before exiting, or the
   telemetry is lost.

Everything is emitted under the `django_opentelemetry` instrumentation scope,
except the Channels middleware, which uses the scope of
`opentelemetry-instrumentation-asgi`. Names follow the OpenTelemetry semantic
conventions where one exists, and `error.type` is the dotted path of the
exception class (only the name for built-in exceptions).

## Settings

All are Django settings, and all are optional:

| Setting | Default | Effect |
|:--|:--|:--|
| `OTEL_TASK_METRICS` | `True` | Task metrics and the `django.tasks.task.failed` event. |
| `OTEL_AUTH_METRICS` | `True` | Authentication metrics and events. |
| `OTEL_AUTH_EVENT_USER_ATTRIBUTES` | `False` | Adds `user.id` and `client.address` to the authentication events. |
| `OTEL_MIGRATION_METRICS` | `True` | The `django.migrations` counter and the `django.migration` event. |
| `OTEL_MODEL_METRICS` | `True` | Model insert, update and delete counters. |
| `OTEL_MODEL_METRICS_MODULE` | `"otel_metrics"` | Module imported from every app to register models; `None` imports none. |

`OTEL_TASK_METRICS`, `OTEL_AUTH_METRICS`, `OTEL_MIGRATION_METRICS`,
`OTEL_MODEL_METRICS` and `OTEL_MODEL_METRICS_MODULE` are read once, when the
app loads: changing them at runtime, or with `override_settings` in tests, has no effect.

## Automatic metrics and events

With the app installed, these are collected from Django signals:

- Tasks (Django's task framework or the `django-tasks` backport):
  `messaging.client.sent.messages`, `messaging.client.consumed.messages`,
  `messaging.process.duration`, `django.tasks.queue.duration`,
  `django.tasks.schedule.delay`, `django.tasks.pending`, `django.tasks.running`,
  and the `django.tasks.task.failed` event. `django.tasks.queue.duration` counts
  from the moment a task was enqueued; for tasks enqueued with `run_after`,
  `django.tasks.schedule.delay` tells how late they started, when the backend
  keeps `run_after` on the task it starts (`django-tasks-db` does,
  `django-tasks-rq` does not). Off with `OTEL_TASK_METRICS = False`.
- Authentication: `django.auth.logins`, `django.auth.logouts`, and the
  `django.auth.login` and `django.auth.logout` events. Only what goes through
  `authenticate()`, `login()` and `logout()` is seen, so most API token
  authentication is not. Off with `OTEL_AUTH_METRICS = False`.
- Migrations: `django.migrations` and the `django.migration` event, for
  applications with a models module. Faked migrations are counted too. Off
  with `OTEL_MIGRATION_METRICS = False`.

Every event also has a short human-readable body, such as `User logged in`;
filter and group by the event name and attributes, not by the body.

The user id and client address are personal data and are only added to the
authentication events with `OTEL_AUTH_EVENT_USER_ATTRIBUTES = True`; enable it
only when the user asks for it. Credentials, e-mail addresses, subjects and
bodies are never recorded.

## Model metrics

`django.model.inserts`, `django.model.updates` and `django.model.deletes`
count saves and deletes, with a `model` attribute, only for registered models.
Receivers are connected to `post_save` and `post_delete` only for those
models, so the others keep Django's fast delete. Prefer registering in a
`otel_metrics.py` module of the app, imported when the app loads, as in the admin:

```python
from django_opentelemetry import model_metrics

from .models import Order, Product


@model_metrics.register(Order)
class OrderMetrics(model_metrics.ModelMetrics[Order]):
    label = "order"  # defaults to the lowercase model label, "shop.order"
    count_deletes = False  # also count_inserts and count_updates

    def get_attributes(self, instance: Order) -> dict[str, str]:
        return {**super().get_attributes(instance), "order.channel": instance.channel}


model_metrics.site.register(Product, label="product", count_updates=False)
```

Turn off the operations the user does not need, especially deletes of models
deleted in bulk, as a `post_delete` receiver disables fast deletes. Keep the
values of added attributes few. `site.unregister(Model)` stops counting a
model; registering one twice raises `AlreadyRegisteredError`.

Register models of other applications, such as `auth.User`, the same way,
from a `otel_metrics.py` module of one of the project's applications. Set
`OTEL_MODEL_METRICS = False` to turn the model metrics off.
`bulk_create()`, `QuerySet.update()` and raw SQL are not counted.

## Opt-in instrumentation

Management commands: add `OTelCommandMixin` before the base class to run the
command inside a span named after it. Override
`get_otel_span_attributes(**options)` and extend `super()`'s result to add
attributes. Never add it to long-running commands such as servers and workers.

```python
from django.core.management.base import BaseCommand
from django_opentelemetry.commands import OTelCommandMixin


class Command(OTelCommandMixin, BaseCommand):
    def handle(self, **options): ...
```

Migration spans and the `django.migration.duration` histogram: override
`migrate` in `<app>/management/commands/migrate.py` of an installed app. If
another installed app already overrides `migrate`, add the mixin to that
command instead.

```python
from django.core.management.commands import migrate
from django_opentelemetry.commands import OTelCommandMixin, OTelMigrateMixin


class Command(OTelCommandMixin, OTelMigrateMixin, migrate.Command):
    pass
```

Faked migrations get no span or duration.

E-mail: subclass the backend in use with `OTelEmailBackendMixin` first and
point `EMAIL_BACKEND` (or the `BACKEND` of a mailer in `MAILERS`, on Django
6.1+) to the subclass. This adds a `send_messages` span,
`django.mail.messages`, `django.mail.send.duration` and the
`django.mail.send.failed` event.

```python
from django.core.mail.backends import smtp
from django_opentelemetry.mail import OTelEmailBackendMixin


class EmailBackend(OTelEmailBackendMixin, smtp.EmailBackend):
    pass
```

## Trace context in models

`django_opentelemetry.fields.TraceParentField` stores a W3C `traceparent`.
Use `auto_current_add=True` to record the current span on creation or
`auto_current=True` on every save (not both); without them, assign a value
yourself. The value is a `TraceParent` with `trace_id`, `span_id`, `sampled`
and `span_context`. Filter with `field__trace_id="<32 hex chars>"`.

```python
from django.db import models
from django_opentelemetry.fields import TraceParentField


class Order(models.Model):
    created_trace = TraceParentField(auto_current_add=True)


Order.objects.filter(created_trace__trace_id="0af7651916cd43dd8448eb211c80319c")
```

A save outside any span keeps the current value (the empty string on creation,
or `None` for a nullable field). `QuerySet.update()` does not set it.

The lookup is a prefix `LIKE`: on PostgreSQL index it with `db_index=True`, or
with `opclasses=["varchar_pattern_ops"]` in a `Meta.indexes` entry. Adding the
field requires a migration.

## Request logs

When an OpenTelemetry logging handler exports Django's logs, add
`django_opentelemetry.log.RequestAttributesFilter` to the `django.request`,
`django.server` and `django.security` loggers (or to the exporting handler).
It replaces the `request` object with `http.request.method`, `url.path`,
`http.route` and `http.response.status_code`. Children such as
`django.security.DisallowedHost` need their own entry when the filter is on
loggers. On a logger, the filter also hides the request from
`AdminEmailHandler`; prefer the handler on Python 3.12+.

## Logging on commit

Wrap a logger in `django_opentelemetry.log.OnCommitLoggerAdapter` to log
records about work done in a transaction only when the transaction of the
default database (or of the one passed as `using=`) commits; a rollback drops
them, and outside a transaction they are logged right away. Records keep the
time, code location and span context of the call. Call it from synchronous code
only; with autocommit turned off and no atomic block it raises
`TransactionManagementError`. It wraps a logger or another adapter, such as a
`logging.LoggerAdapter` that adds an `extra`; only the `process` of the wrapped
adapters runs, so a custom `log` on them is bypassed.

```python
logger = OnCommitLoggerAdapter(logging.getLogger(__name__))
logger.info("Order shipped", extra={"event.name": "order.shipped", "order.id": order.pk})
```

To emit events through the OpenTelemetry Logs API instead of `logging`, use
`django_opentelemetry.log.OTelOnCommitLogger`, which takes the arguments of
`opentelemetry.logs.get_logger` plus `using=`, and defers `emit` the same way,
keeping the timestamp and span context of the call:

```python
logger = OTelOnCommitLogger(__name__)
logger.emit(event_name="order.shipped", severity_number=logs.SeverityNumber.INFO, attributes={"order.id": order.pk})
```

## Django Channels

With the `channels` extra, wrap the ASGI application with
`django_opentelemetry.contrib.channels.OpenTelemetryMiddleware`. It accepts
the arguments of `opentelemetry-instrumentation-asgi`'s middleware, traces
HTTP and WebSocket scopes as that middleware does, and adds `consume <channel>`
consumer spans, `messaging.client.consumed.messages` and
`messaging.process.duration` for channel layer messages (`channel` scopes, as
consumed by `runworker`).

WebSocket connections are measured with `websocket.server.connections`
(handshakes, with `websocket.handshake.outcome` `accepted` or `rejected`: a
`websocket.close` or `websocket.http.response.start` before the accept, an
exception, with `error.type`, or returning without answering), `websocket.server.active_connections` (accepted
connections that are open) and `websocket.server.connection.duration` (seconds
from the accept until the application returns). All have `url.scheme`; to tell
consumers apart, use the spans, as the route is not resolved yet when the
middleware runs.

```python
from channels.routing import ChannelNameRouter, ProtocolTypeRouter
from django.core.asgi import get_asgi_application
from django_opentelemetry.contrib.channels import OpenTelemetryMiddleware

from thumbnails.consumers import ThumbnailConsumer

application = OpenTelemetryMiddleware(
    ProtocolTypeRouter(
        {
            "http": get_asgi_application(),
            "channel": ChannelNameRouter({"thumbnails": ThumbnailConsumer.as_asgi()}),
        }
    )
)
```

Wrap the whole router once; do not also add `OpenTelemetryMiddleware` from
`opentelemetry-instrumentation-asgi`, or HTTP and WebSocket requests are traced
twice.

## Troubleshooting

If nothing is exported, check that the SDK providers are configured in that
process and, for short-lived processes, flushed before exit. If a setting seems
ignored, check that it is a Django setting named exactly as above and that it
is set before the app loads. If no task metrics appear on Django 5.2, install
the `tasks` extra and use the `django-tasks` backend. If model metrics are
missing, check that the model is registered in a `otel_metrics.py` module of an
installed application, or in the module named by `OTEL_MODEL_METRICS_MODULE`.
For the
complete metric, attribute and event reference, consult the installed
package's README and source.
