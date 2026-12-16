# Contributing to django-opentelemetry

## Setup

Install [Hatch](https://hatch.pypa.io/) 1.18 or newer. It manages every environment,
so there is no virtual environment to create or activate.

Changes must work on every Python and Django version declared in `pyproject.toml`
(Python 3.10 to 3.15, Django 5.2, 6.0 and 6.1; Python 3.15 on Django 6.1 only), with and
without the optional extras.

## Project structure

- Application code lives in `src/django_opentelemetry/`, one module per instrumented part
  of Django: signal receivers registered by `apps.py` (`task_signals.py`,
  `auth_signals.py`, `migration_signals.py`), the model metrics registry, which connects
  receivers only to the registered models (`model_metrics.py`), opt-in mixins
  (`commands.py`, `mail.py`), the `TraceParentField` model field (`fields.py`), and the
  `RequestAttributesFilter` logging filter, `OnCommitLoggerAdapter` and `OTelOnCommitLogger`
  (`log.py`).
- `features.py` holds the accessors of the `OTEL_*` settings, `_errors.py` the
  `error.type` values, and `_compat.py` the imports that depend on the Python version.
- Integrations with optional third-party packages are installed through extras:
  - `channels`: the Django Channels middleware, in `src/django_opentelemetry/contrib/channels/`.
    Never import `contrib` from the rest of the package.
  - `tasks`: the `django-tasks` backport, imported by `task_signals.py` only when it is
    installed, next to Django's own task framework on Django 6.0 and later.
- The package has no models or migrations of its own. Tests live in `tests/` and use the
  Django project in `testproj/`; `tests` is itself an installed app, with the models and
  the management commands the tests use.

## Checks

CI runs all of these:

```console
hatch test                            # current Python
hatch test tests/test_fields.py       # a single file
hatch test --all                      # the full Python/Django matrix
hatch check code                      # Ruff lint
hatch check fmt                       # Ruff formatting
hatch check types                     # mypy and Pyrefly, strict mode
hatch run deptry .                    # dependency declarations
```

## Tests

Every behavior change needs tests:

- Group the tests for a class in one `Test<Name>` class, like `tests/test_fields.py`,
  in the same order as the source file. Tests for signal receivers are module-level
  `test_<scenario>` functions, like the neighboring ones.
- Assert on the emitted telemetry with the in-memory exporters of `tests/conftest.py`
  (`span_exporter`, `metric_reader`, `log_exporter`), and find metric data points with
  `tests.utils.get_data_point`.
- Mark tests that touch the database with `pytest.mark.django_db`.

## Conventions

- Preserve strict typing and the existing type annotations; production code is checked
  with mypy and Pyrefly.
- Follow the Ruff configuration, including the 120-character line limit.
- Read the `OTEL_*` Django settings only through the accessors in
  `src/django_opentelemetry/features.py`; never call `getattr(settings, "OTEL_*", ...)`
  anywhere else.
- Depend only on `opentelemetry-api` and `opentelemetry-semantic-conventions` at runtime;
  the SDK is a test dependency. Never configure providers: emit through the global ones,
  under the `django_opentelemetry` instrumentation scope (the Channels middleware uses the
  tracer and meter of the `opentelemetry-instrumentation-asgi` middleware it extends).
- Follow the OpenTelemetry semantic conventions for span, metric, event and attribute
  names whenever one exists. Use the constants of the stable
  `opentelemetry.semconv.attributes` modules for the names they define; never import
  `opentelemetry.semconv._incubating`, which has no stability guarantees.
- Set `error.type` with `django_opentelemetry._errors.exception_type`, so it has the same
  value everywhere.
- Never record credentials, e-mail addresses, subjects, bodies or query strings. Personal
  data, such as user ids and client addresses, is recorded only behind a setting that is
  off by default.
- Code that needs an optional package must not be imported unless that package is
  installed.
- Never commit to `main` (the `no-commit-to-branch` pre-commit hook enforces it). Name the
  branch after the type and subject of the change, such as `feat/model-registry` or
  `docs/agent-skill`.

## GitHub Actions

- Every action used in `.github/workflows/` (and local `action.yml` files) is pinned by
  `.github/workflows/actions.lock`, managed by the `gh actions-lock` extension.
- After editing a workflow or `action.yml`, run `gh actions-lock` and commit the lockfile in
  the same change. Never edit `actions.lock` by hand.
- Check with `gh actions-lock --verify` (read-only). If a tag moved upstream, investigate
  before running `gh actions-lock --relock`; never use `--accept-moved` without confirming
  why the commit disappeared.
- New workflows must declare minimal `permissions` and use `persist-credentials: false` on
  `actions/checkout`.

## Documentation

- Update `README.md` when a change affects documented behavior, emitted telemetry, public
  APIs, configuration, installation, or usage.
- Add user-visible changes, including renamed telemetry and changed attribute values, to
  the `[Unreleased]` section of `CHANGELOG.md`.

## Pull requests

Keep them small and focused. Describe what changed and why, how it was tested, and any
breaking changes, renamed telemetry, or actions required from users.

## Issues

Include the django-opentelemetry, Python, Django, `opentelemetry-api` and, when relevant,
Channels or `django-tasks` versions, steps to reproduce, the expected and observed
behavior, and any traceback. Leave out tokens, credentials, and private data.
