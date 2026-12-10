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

- Add `"django_opentelemetry"` to `INSTALLED_APPS` and configure the
  OpenTelemetry SDK providers; see [Set up](#set-up).
- Task, authentication and migration metrics and events are automatic; turn
  them off with `OTEL_TASK_METRICS`, `OTEL_AUTH_METRICS` and
  `OTEL_MIGRATION_METRICS`.
- Model metrics are opt-in per model, with `Meta.metric_label` or
  `OTEL_EXTRA_MODELS`; see [Model metrics](#model-metrics).
- Trace management commands with `OTelCommandMixin`, migrations with
  `OTelMigrateMixin` and e-mail with `OTelEmailBackendMixin`; see
  [Opt-in instrumentation](#opt-in-instrumentation).
- Store a span context in a model with `TraceParentField`; see
  [Trace context in models](#trace-context-in-models).
- Add `RequestAttributesFilter` to Django's request loggers before exporting
  logs; see [Request logs](#request-logs).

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

Everything is emitted under the `django_opentelemetry` instrumentation scope.
Names follow the OpenTelemetry semantic conventions where one exists, and
`error.type` is the dotted path of the exception class (only the name for
built-in exceptions).

## Automatic metrics and events

With the app installed, these are collected from Django signals:

- Tasks (Django's task framework or the `django-tasks` backport):
  `messaging.client.sent.messages`, `messaging.client.consumed.messages`,
  `messaging.process.duration`, `django.tasks.queue.duration`,
  `django.tasks.pending`, `django.tasks.running`, and the
  `django.tasks.task.failed` event. Off with `OTEL_TASK_METRICS = False`.
- Authentication: `django.auth.logins`, `django.auth.logouts`, and the
  `django.auth.login` and `django.auth.logout` events. Only what goes through
  `authenticate()`, `login()` and `logout()` is seen, so most API token
  authentication is not. Off with `OTEL_AUTH_METRICS = False`.
- Migrations: `django.migrations` and the `django.migration` event, for
  applications with a models module. Faked migrations are counted too. Off
  with `OTEL_MIGRATION_METRICS = False`.

The user id and client address are personal data and are only added to the
authentication events with `OTEL_AUTH_EVENT_USER_ATTRIBUTES = True`; enable it
only when the user asks for it. Credentials, e-mail addresses, subjects and
bodies are never recorded.

## Model metrics

`django.model.inserts`, `django.model.updates` and `django.model.deletes`
count saves and deletes, with a `model` attribute, only for models that have a
label. Give a model a label in its `Meta`:

```python
class Order(models.Model):
    class Meta:
        metric_label = "order"
```

For models the project does not own, map their label to a metric label in
settings: `OTEL_EXTRA_MODELS = {"auth.User": "user"}`. Set
`OTEL_MODEL_META = False` to stop the app from adding `metric_label` to the
allowed `Meta` options, and `OTEL_MODEL_METRICS = False` to turn the model
metrics off. These counters come from `post_save` and `post_delete`, so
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

## Django Channels

With the `channels` extra, wrap the ASGI application with
`django_opentelemetry.contrib.channels.OpenTelemetryMiddleware`. It accepts
the arguments of `opentelemetry-instrumentation-asgi`'s middleware, traces
HTTP and WebSocket scopes as that middleware does, and adds `consume <channel>`
consumer spans, `messaging.client.consumed.messages` and
`messaging.process.duration` for channel layer messages.

## Troubleshooting

If nothing is exported, check that the SDK providers are configured in that
process and, for short-lived processes, flushed before exit. If a setting seems
ignored, check that it is a Django setting named exactly as above. For the
complete metric, attribute and event reference, consult the installed
package's README and source.
