# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases up to 0.0.3 are described in the [GitHub releases](https://github.com/hartungstenio/django-opentelemetry/releases).

## [Unreleased]

## [0.5.0] - 2026-12-30

### Added

- Task metric `django.tasks.schedule.delay`, with how long after its `run_after` a scheduled task started running: `django.tasks.queue.duration` counts from the moment the task was enqueued, so it includes the wait until that time. It is recorded only when the backend keeps `run_after` on the task it starts, as the database backend does and the RQ one does not.

## [0.4.0] - 2026-12-17

### Added

- WebSocket metrics in the Channels middleware: `websocket.server.connections`, with the handshakes the application accepted or rejected in `websocket.handshake.outcome`, `websocket.server.active_connections`, with the accepted connections that are open, and `websocket.server.connection.duration`, with how long they lasted.
- `django_opentelemetry.model_metrics`, to register the models whose inserts, updates and deletes are counted, as models are registered in the admin: `register()` decorates a `ModelMetrics` subclass, generic in the model, and `site.register()` takes its options as keyword arguments. `label` sets the `model` attribute, `count_inserts`, `count_updates` and `count_deletes` turn each counter on or off, and `get_attributes()` adds attributes. A `otel_metrics.py` module of every installed application is imported when the app loads; set `OTEL_MODEL_METRICS_MODULE` to import another module, or to `None` to import none.

### Changed

- The `django.auth.login`, `django.auth.logout`, `django.migration`, `django.mail.send.failed` and `django.tasks.task.failed` events now have a human-readable body, such as `User logged in` or `Applied migration sessions.0001_initial`, for backends that show only the body of log records.
- The `post_save` and `post_delete` receivers of the model metrics are connected only to the registered models, instead of to every model, so Django can fast delete the others again.

### Removed

- **Breaking:** `django_opentelemetry.model_signals` and its `on_model_insert_or_update` and `on_model_delete` receivers. Code that disconnected them to keep fast deletes can drop the `disconnect` calls, or register the model with `count_deletes=False`.
- **Breaking:** the `metric_label` option of model `Meta`, and the `OTEL_MODEL_META` and `OTEL_EXTRA_MODELS` settings. Register the models in a `otel_metrics.py` module instead, with `site.register(Model, label="...")`. A `Meta` that still sets `metric_label` makes Django raise `TypeError` when the models load.

## [0.3.0] - 2026-12-16

### Added

- `django_opentelemetry.log.OnCommitLoggerAdapter`, a logger adapter that logs only once the current transaction of the default database, or of the one given as `using`, commits and drops the record on a rollback. The record keeps the time and the code location of the call, and is handled in its context, so it belongs to the span current when it was logged.
- `django_opentelemetry.log.OTelOnCommitLogger`, an OpenTelemetry logger that, in the same way, emits only once the current transaction commits, with the timestamp and the context of the call. It takes the arguments of `opentelemetry.logs.get_logger`, and `using`.

## [0.2.0] - 2026-12-10

### Added

- `django_opentelemetry.fields.TraceParentField`, a model field that stores a span context in the W3C `traceparent` format. With `auto_current_add=True` it stores the context of the current span when the instance is created, and with `auto_current=True` on every save, as `auto_now_add` and `auto_now` do for dates. Its value is a `TraceParent`, with `trace_id`, `span_id`, `sampled` and `span_context`, and the `trace_id` lookup filters by trace.
- `django_opentelemetry.log.RequestAttributesFilter`, a logging filter that replaces the request object Django attaches to the records of `django.request`, `django.server` and `django.security.*` with `http.request.method`, `url.path`, `http.route` and `http.response.status_code`, so handlers that export every attribute of the record can export them.
- Migration metrics: the `django.migrations` counter counts the migrations `migrate` applies and unapplies, by application, operation and database alias. Set `OTEL_MIGRATION_METRICS = False` to turn it off.
- `django_opentelemetry.commands.OTelMigrateMixin`, a mixin for an overridden `migrate` command that runs each migration inside a span and records its duration in the `django.migration.duration` histogram, with `error.type` when it fails.
- `django_opentelemetry.mail.OTelEmailBackendMixin`, a mixin for e-mail backends that runs each call to `send_messages` inside a span, counts the messages in the `django.mail.messages` counter, as a `success` or a `failure`, and records the duration of the call in the `django.mail.send.duration` histogram, with the backend and, on Django 6.1 and later, the alias of the mailer.
- The `django.tasks.task.failed` event, emitted as an OpenTelemetry log record when a task fails, with the id of the task result and the type and stack trace of the exception.
- The `django.auth.login` and `django.auth.logout` events, emitted as OpenTelemetry log records on each successful or failed login and on each logout. Set `OTEL_AUTH_EVENT_USER_ATTRIBUTES = True` to add the id of the user and the address of the client.
- The `django.migration` event, emitted as an OpenTelemetry log record for each migration `migrate` applies or unapplies, with the name of the migration.
- The `django.mail.send.failed` event, emitted as an OpenTelemetry log record by `OTelEmailBackendMixin` when messages fail, with the number of messages that failed.
- A `django-opentelemetry` Agent Skill, following the [Library Skills](https://library-skills.io/) project, bundled with the package for integrating and using the library in Django projects.
- Documentation of the model metrics (`Meta.metric_label`, `OTEL_EXTRA_MODELS`, `OTEL_MODEL_META` and `OTEL_MODEL_METRICS`) and of the Django Channels middleware in the README.

### Changed

- Every span and metric is now emitted under the `django_opentelemetry` instrumentation scope, instead of one scope per module (such as `django_opentelemetry.commands` and `django_opentelemetry.auth_signals`).
- `opentelemetry-api` 1.46 or later is now required, for the stable logs API.
- `opentelemetry-semantic-conventions` is now a dependency, for the names of the stable attributes.
- `error.type` now has the same value everywhere, the one the OpenTelemetry SDK records in `exception.type`: the dotted path of the exception class, as `django.core.management.base.CommandError`, or only its name for built-in exceptions, as `ValueError`. Commands, migrations and e-mails recorded only the name of the class, and tasks recorded built-in exceptions with the `builtins.` prefix.
- The `django.auth.logouts` counter now has `django.auth.backend`, the backend that logged the user in.

## [0.1.0] - 2026-12-06

### Added

- Support for Django 6.1 and Python 3.14 and 3.15 (3.15 on Django 6.1 only).
- The package now ships the `py.typed` marker, so type checkers use its annotations.
- Task metrics `messaging.process.duration`, with how long tasks ran, and `django.tasks.queue.duration`, with how long they waited in the queue.
- The task metrics now carry the name of the task, in `django.tasks.task.name`.
- Authentication metrics `django.auth.logins` and `django.auth.logouts`, from the signals of `django.contrib.auth`. Turn them off with `OTEL_AUTH_METRICS = False`.
- `django_opentelemetry.commands.OTelCommandMixin`, which runs a management command inside a span named after the command, following the semantic conventions for CLI programs (`process.command_args`, `process.executable.name`, `process.exit.code`, `process.pid`, and `error.type` on failure). The starting attributes can be changed by overriding `get_otel_span_attributes`.

### Changed

- **Breaking:** model operation metrics are now named `django.model.inserts`, `django.model.updates` and `django.model.deletes`, replacing `django_model_inserts`, `django_model_updates` and `django_model_deletes`.
- **Breaking:** the Channels middleware records the messaging system in `messaging.system.name`, as the semantic conventions name it, in place of `messaging.system`. This applies to its spans and to its metrics.
- **Breaking:** the task metrics follow the OpenTelemetry naming and the messaging semantic conventions. The `django_tasks_*` metrics are gone:
  - `django_tasks_enqueued` is now `messaging.client.sent.messages`.
  - `django_tasks_success` and `django_tasks_failed` are now `messaging.client.consumed.messages`, with `error.type` on failures.
  - `django_tasks_pending` and `django_tasks_running` are now `django.tasks.pending` and `django.tasks.running`.
  - `django_tasks_started` has no replacement.
- **Breaking:** the attributes of the task metrics are now `messaging.system.name` (`django_tasks`), `messaging.destination.name` (the queue), `messaging.operation.name`, `django.tasks.backend` and `django.tasks.task.name`, in place of `backend` and `queue_name`.
- The `channels` extra now declares `asgiref`, which the Channels middleware imports directly.

[Unreleased]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hartungstenio/django-opentelemetry/compare/v0.0.3...v0.1.0
