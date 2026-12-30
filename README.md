# django-opentelemetry

[![PyPI - Version](https://img.shields.io/pypi/v/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/django-opentelemetry.svg)](https://pypi.org/project/django-opentelemetry)

Following the [Library Skills](https://library-skills.io/) project, the installed package includes a `django-opentelemetry` Agent Skill under `django_opentelemetry/.agents/skills/django-opentelemetry/SKILL.md` to help coding agents integrate and use the library in Django projects.

-----

## Table of Contents

- [Installation](#installation)
- [Task metrics](#task-metrics)
- [Authentication metrics](#authentication-metrics)
- [Migration metrics](#migration-metrics)
- [Model metrics](#model-metrics)
- [Management commands](#management-commands)
- [E-mail](#e-mail)
- [Trace context in models](#trace-context-in-models)
- [Request logs](#request-logs)
- [Logging on commit](#logging-on-commit)
- [Django Channels](#django-channels)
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
| `django.tasks.queue.duration` | Histogram (s) | How long tasks waited in the queue before they started running, from the moment they were enqueued: for a scheduled task, that includes the wait until its `run_after`. |
| `django.tasks.schedule.delay` | Histogram (s) | How long after their `run_after` the scheduled tasks started running, never negative. Recorded only for tasks enqueued with `run_after`, and only when the backend keeps it on the task it starts: the database backend of `django-tasks-db` does, the one of `django-tasks-rq` does not. |
| `django.tasks.pending` | UpDownCounter | Tasks waiting to run. |
| `django.tasks.running` | UpDownCounter | Tasks currently running. |

Every metric has the attributes `messaging.system.name` (`django_tasks`), `messaging.destination.name` (the queue), `messaging.operation.name`, `django.tasks.backend` (the alias of the backend) and `django.tasks.task.name` (the dotted path of the task function).

When a task fails, the `django.tasks.task.failed` event is emitted, as an OpenTelemetry log record with severity `ERROR`, in the context of the span that is current when the task finishes, with the body `Task <task path> failed`. It has the attributes of the metrics, plus `error.type`, `messaging.message.id` (the id of the task result) and, when the backend recorded the exception, `exception.type` and `exception.stacktrace`.

Set `OTEL_TASK_METRICS = False` to turn the task metrics and the event off.

## Authentication metrics

With `django_opentelemetry` in `INSTALLED_APPS`, the logins and logouts announced by the signals of `django.contrib.auth` are counted:

| Metric | Type | Description |
|---|---|---|
| `django.auth.logins` | Counter | Login attempts. `django.auth.login.result` is `success` or `failure`; successful logins also have `django.auth.backend`, the dotted path of the backend that accepted the user. Failed logins have no backend, as Django tries every backend and does not say which one rejected the user. |
| `django.auth.logouts` | Counter | Logouts, with `django.auth.backend`, the dotted path of the backend that logged the user in. |

Only what goes through `django.contrib.auth.authenticate()`, `login()` and `logout()` is counted. Authentication that does not use them, as most token authentication of API frameworks, is not.

Each login, successful or not, also emits the `django.auth.login` event, as an OpenTelemetry log record in the context of the current span. It has the attributes of the `django.auth.logins` counter, with severity `INFO` and the body `User logged in` for successful logins, and `WARN` and `Login failed` for failed ones.

Each logout of a logged in user emits the `django.auth.logout` event, with the attributes of the `django.auth.logouts` counter, severity `INFO` and the body `User logged out`. Sessions that expire or are deleted without a call to `logout()` emit nothing.

The id of the user and the address of the client are personal data, so they are only added to the events with `OTEL_AUTH_EVENT_USER_ATTRIBUTES = True`: `user.id`, the primary key of the user, on successful logins and on logouts, and `client.address`, the `REMOTE_ADDR` of the request, when there is one. Behind a proxy, `REMOTE_ADDR` is the address of the proxy.

Usernames and other credentials are never recorded.

Set `OTEL_AUTH_METRICS = False` to turn the authentication metrics and events off.

## Migration metrics

With `django_opentelemetry` in `INSTALLED_APPS`, the migrations executed by `migrate` are counted, from the `post_migrate` signal:

| Metric | Type | Description |
|---|---|---|
| `django.migrations` | Counter | Migrations executed. `django.migration.operation` is `apply` or `unapply`, `django.migration.app` is the label of the application the migration belongs to and `django.db.alias` is the alias of the database. |

Each migration executed also emits the `django.migration` event, as an OpenTelemetry log record with severity `INFO` and the body `Applied migration <app>.<name>` (or `Unapplied migration …`). It has the attributes of the counter, plus `django.migration.name`, such as `0002_order_status`. The events are emitted when `migrate` finishes, in the context of the span that is current then.

`post_migrate` does not say which migrations were faked, so migrations applied or unapplied with `--fake` are counted and emit events too. Django only sends `post_migrate` to applications with a models module, so the migrations of an application without one are neither counted nor emit events.

`migrate` usually runs in a short-lived process: configure a meter provider and a logger provider in it, and shut them down before the process exits, or the counts and events are lost.

Set `OTEL_MIGRATION_METRICS = False` to turn the migration metrics and events off.

### Migration duration

Django has no signal for single migrations, so measuring each one requires overriding the `migrate` command. Add `OTelMigrateMixin` to it, in `<app>/management/commands/migrate.py` of any application in `INSTALLED_APPS`:

```python
from django.core.management.commands import migrate
from django_opentelemetry.commands import OTelCommandMixin, OTelMigrateMixin


class Command(OTelCommandMixin, OTelMigrateMixin, migrate.Command):
    pass
```

Each migration that is applied or unapplied then runs inside a span named after the operation and the migration, such as `apply orders.0002_order_status`, and its duration is recorded:

| Metric | Type | Description |
|---|---|---|
| `django.migration.duration` | Histogram (s) | How long migrations ran, with `django.migration.app`, `django.migration.operation`, `django.db.alias` and, when the migration failed, `error.type`. |

The spans have the same attributes, plus `django.migration.name`; the name is left out of the metric because it grows with every new migration. `OTelCommandMixin` is optional: with it, the migration spans are children of a span for the whole command. Faked migrations are not measured.

If another application in `INSTALLED_APPS` also overrides `migrate`, Django uses the one that comes first: combine the mixin into that command instead.

## Model metrics

With `django_opentelemetry` in `INSTALLED_APPS`, the inserts, updates and deletes of the models you register are counted, from the `post_save` and `post_delete` signals:

| Metric | Type | Description |
|---|---|---|
| `django.model.inserts` | Counter | Instances created. |
| `django.model.updates` | Counter | Instances updated. |
| `django.model.deletes` | Counter | Instances deleted. |

Every metric has the attribute `model`. Models that are not registered are not counted, and no receiver is connected to their signals, so Django can still [fast delete](https://docs.djangoproject.com/en/stable/ref/models/querysets/#delete) them.

Register models in a `otel_metrics.py` module of their application, as you register them in the admin in `admin.py`. It is imported when the app loads:

```python
# shop/otel_metrics.py
from django_opentelemetry import model_metrics

from .models import Customer, Order, Product


@model_metrics.register(Order)
class OrderMetrics(model_metrics.ModelMetrics[Order]):
    label = "order"
    count_deletes = False  # post_delete is not connected for Order

    def get_attributes(self, instance: Order) -> dict[str, str]:
        return {**super().get_attributes(instance), "order.channel": instance.channel}


model_metrics.site.register(Product, label="product")
model_metrics.site.register(Customer)  # model="shop.customer"
```

`ModelMetrics` options, also accepted as keyword arguments of `site.register()`:

| Option | Default | Description |
|---|---|---|
| `label` | the lowercase label of the model, such as `shop.order` | Value of the `model` attribute. |
| `count_inserts` | `True` | Count `django.model.inserts`. |
| `count_updates` | `True` | Count `django.model.updates`. `post_save` is not connected when inserts and updates are both off. |
| `count_deletes` | `True` | Count `django.model.deletes`. `post_delete` is not connected when it is off. |

Override `get_attributes(instance)` to add attributes, and keep their values few, as each combination is a separate time series. A model registered twice raises `AlreadyRegisteredError`; `site.unregister(Model)` stops counting it. Set `OTEL_MODEL_METRICS_MODULE` to look for another module name instead of `otel_metrics`, or to `None` to not look for any.

Models of other applications, such as `auth.User`, are registered the same way, from a `otel_metrics.py` module of one of your applications.

`bulk_create()`, `QuerySet.update()` and raw SQL do not send the signals, so they are not counted. `QuerySet.delete()` of a model that counts deletes is counted, as Django sends `post_delete` for each instance it deletes.

Set `OTEL_MODEL_METRICS = False` to turn the model metrics off. `OTEL_MODEL_METRICS` and `OTEL_MODEL_METRICS_MODULE` are read when the app loads.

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

## E-mail

Django has no signal for e-mails, so measuring them requires overriding the e-mail backend. Add `OTelEmailBackendMixin` to the backend you use, in a module of your project:

```python
from django.core.mail.backends import smtp
from django_opentelemetry.mail import OTelEmailBackendMixin


class EmailBackend(OTelEmailBackendMixin, smtp.EmailBackend):
    pass
```

And point `EMAIL_BACKEND`, or the `BACKEND` of a mailer in `MAILERS` on Django 6.1 and later, to it. Any backend works, including those of third-party packages.

Each call to `send_messages`, which is how every e-mail is sent, including those of `send_mail`, `mail_admins` and `AdminEmailHandler`, then runs inside a `send_messages` span and is measured:

| Metric | Type | Description |
|---|---|---|
| `django.mail.messages` | Counter | Messages the backend was asked to send. `django.mail.result` is `success` or `failure`, with `error.type` when the backend raised an exception. |
| `django.mail.send.duration` | Histogram (s) | How long the calls to `send_messages` took, with `error.type` when they failed. |

Every metric has `django.mail.backend`, the dotted path of the backend, and, for a mailer of `MAILERS`, `django.mail.mailer`, its alias. The span has the same attributes, plus `django.mail.message.count`, the number of messages in the call.

A backend that fails silently returns how many messages it sent: the remaining ones are counted as failures, without `error.type`. When the backend raises an exception, there is no way to know how many messages it sent before it, so all the messages of the call are counted as failures.

When messages fail, the `django.mail.send.failed` event is emitted, as an OpenTelemetry log record with severity `ERROR`, in the context of the `send_messages` span, with the body `Failed to send <failed> of <total> e-mail messages`. It has the attributes of the metrics, `django.mail.message.count`, the number of messages in the call, and `django.mail.message.failed.count`, the number of messages that failed. The message of the exception is left out, as the exceptions of `smtplib` have the addresses in it.

Addresses, subjects and bodies are never recorded.

## Trace context in models

`TraceParentField` stores a span context in a model, in a single column, in the [W3C `traceparent` format](https://www.w3.org/TR/trace-context/#traceparent-header) (`00-<trace id>-<span id>-<trace flags>`).

It can store the context of the span that is current when the instance is saved, so a row can be traced back to what created or changed it. The options work as `auto_now` and `auto_now_add` do for dates:

```python
from django.db import models
from django_opentelemetry.fields import TraceParentField


class Order(models.Model):
    created_trace = TraceParentField(auto_current_add=True)  # when the instance is created
    updated_trace = TraceParentField(auto_current=True)  # on every save
    origin_trace = TraceParentField(blank=True)  # set by you
```

Either option makes the field blank and not editable, and the two cannot be used together. A save made outside of any span keeps the value the instance has, which on creation is the empty string, or `None` when the field is declared with `null=True`. As with `auto_now`, `QuerySet.update()` does not change the field, and `save(update_fields=...)` only does when the field is listed.

Without the options, the field stores what you assign to it, such as the context a request arrived with, and validates that it is a `traceparent`.

In Python the value is a `TraceParent`, a string with the parts of the context as properties:

```python
order.created_trace.trace_id  # "0af7651916cd43dd8448eb211c80319c"
order.created_trace.span_id  # "b7ad6b7169203331"
order.created_trace.sampled  # True when the trace was sampled
order.created_trace.span_context  # an opentelemetry.trace.SpanContext, to link spans to it
```

Filter by trace with the `trace_id` lookup, which matches by the prefix of the stored value:

```python
Order.objects.filter(created_trace__trace_id="0af7651916cd43dd8448eb211c80319c")
```

### Indexing the field

The lookup is a `LIKE '00-<trace id>-%'`, so the index has to serve prefix matches. On PostgreSQL an ordinary B-tree index only does that in a database with the `C` collation; in any other, the index needs the `varchar_pattern_ops` operator class.

The simplest way is `db_index=True`, for which Django creates both the ordinary index and, on PostgreSQL, the one with `varchar_pattern_ops`:

```python
created_trace = TraceParentField(auto_current_add=True, db_index=True)
```

An index declared in `Meta.indexes` is created as written, so name the operator class there. This also lets the index leave out the rows that have no trace:

```python
class Order(models.Model):
    created_trace = TraceParentField(auto_current_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["created_trace"],
                name="order_created_trace_like",
                opclasses=["varchar_pattern_ops"],
                condition=~models.Q(created_trace=""),
            ),
        ]
```

Without `opclasses`, PostgreSQL scans the whole table for this lookup. On other databases, check the plan of the query before relying on an index.

## Request logs

Django logs to `django.request`, `django.server` and `django.security.*` with the request object in the `request` attribute of the record. A handler that exports every attribute of the record, as the one of `opentelemetry-instrumentation-logging` does, cannot export an object: it warns about it on every record and exports the representation of the request, query string included.

`RequestAttributesFilter` removes `request` from the record and records `http.request.method`, `url.path`, `http.route` (when the request was resolved) and `http.response.status_code` in its place. The query string is never recorded.

Add it to the loggers in `LOGGING`:

```python
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_attributes": {
            "()": "django_opentelemetry.log.RequestAttributesFilter",
        },
    },
    "loggers": {
        "django.request": {"filters": ["request_attributes"]},
        "django.server": {"filters": ["request_attributes"]},
        "django.security": {"filters": ["request_attributes"]},
    },
}
```

A filter on a logger only sees what is logged to that very logger, not to its children, so `django.security.DisallowedHost` and the like need their own entry, or the filter on the handler instead.

On a logger, the filter changes the record for every handler that follows, so a handler that needs the request, as `AdminEmailHandler` does, no longer finds it. Added to a single handler with `addFilter`, it changes the record only for that handler, on Python 3.12 and later.

## Logging on commit

A record logged inside a transaction tells something happened even when the transaction later rolls back, or runs again on a retry. `OnCommitLoggerAdapter` holds the record until the transaction of the default database commits, or of the one given as `using`, and drops it on a rollback:

```python
import logging

from django.db import transaction

from django_opentelemetry.log import OnCommitLoggerAdapter

logger = OnCommitLoggerAdapter(logging.getLogger(__name__))

with transaction.atomic():
    order.ship()
    logger.info("Order shipped", extra={"event.name": "order.shipped", "order.id": order.pk})
```

The record is made when it is logged, with the time and the code location of the call, and handled on commit in the context of the call, so the OpenTelemetry handler links it to the span that was current when it was logged. Outside a transaction it is logged right away. An error raised while the record is handled on commit, by a logging filter for instance, is logged by Django instead of raised, so the other `on_commit` callbacks still run. As `transaction.on_commit`, it must be called from synchronous code, and it raises `TransactionManagementError` when autocommit was turned off with `transaction.set_autocommit(False)` and there is no atomic block.

It wraps a logger or another adapter, such as a `logging.LoggerAdapter` that adds an `extra` to every record. Only the `process` method of the adapters it wraps is applied, so a `log` they override is bypassed.

To emit through the OpenTelemetry Logs API instead, without going through `logging` and the handlers of `LOGGING`, use `OTelOnCommitLogger`. It takes the arguments of `opentelemetry.logs.get_logger`, and `using`:

```python
from opentelemetry import logs

from django_opentelemetry.log import OTelOnCommitLogger

logger = OTelOnCommitLogger(__name__)

with transaction.atomic():
    order.ship()
    logger.emit(event_name="order.shipped", severity_number=logs.SeverityNumber.INFO, attributes={"order.id": order.pk})
```

The record is made when it is emitted, so its timestamp and its context, with the span, are those of the call. A `LogRecord` given whole is emitted as it is. Errors on commit, synchronous code and autocommit behave as with `OnCommitLoggerAdapter`.

## Django Channels

Install the `channels` extra:

```console
pip install "django-opentelemetry[channels]"
```

And wrap the ASGI application with `OpenTelemetryMiddleware`:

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

It extends the middleware of `opentelemetry-instrumentation-asgi` and takes the same arguments: HTTP and WebSocket connections are traced as that middleware does. The messages of the channel layer that a `runworker` process consumes, which that middleware ignores, run inside a `consume <channel>` span, with `messaging.system.name` (`django_channels`), `messaging.operation.name` (`consume`), `messaging.operation.type` (`process`) and `messaging.destination.name` (the channel), and are measured:

| Metric | Type | Description |
|---|---|---|
| `messaging.client.consumed.messages` | Counter | Channel layer messages consumed. |
| `messaging.process.duration` | Histogram (s) | How long the messages took to process. |

Both metrics have the attributes `messaging.system.name`, `messaging.operation.name` and `messaging.destination.name`.

WebSocket connections are also measured, as the semantic conventions define no WebSocket metrics:

| Metric | Type | Description |
|---|---|---|
| `websocket.server.connections` | Counter | Handshakes the application answered, with `websocket.handshake.outcome`: `accepted` when it sent `websocket.accept`, `rejected` when it sent `websocket.close` or, with the WebSocket Denial Response extension, `websocket.http.response.start` first, raised before accepting (with `error.type`), or returned without answering, which the server refuses with HTTP 403. |
| `websocket.server.active_connections` | UpDownCounter | Accepted connections that are open. |
| `websocket.server.connection.duration` | Histogram (s) | How long accepted connections lasted, from the accept until the application returned, with `error.type` when it raised. |

The three metrics have the attribute `url.scheme` (`ws` or `wss`). A connection the client drops before the application answers is not counted, and neither are the URLs given in `excluded_urls`.

## License

`django-opentelemetry` is distributed under the terms of the [MIT](https://spdx.org/licenses/MIT.html) license.
