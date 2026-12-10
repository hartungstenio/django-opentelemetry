# Project Guidelines

## Project Structure

- Application code lives in `src/django_opentelemetry/`.
- Integrations with optional third-party packages live in `src/django_opentelemetry/contrib/` and are installed through extras (`channels`, `tasks`).
- Tests live in `tests/` and use the Django project in `testproj/`. `tests` is itself an installed app, with the models used by the tests.

## Development Commands

- Run the full test matrix with `hatch test --all`.
- Run focused tests with `hatch run pytest tests/<test_file>.py`.
- Run code quality checks with `hatch check code`.
- Verify formatting with `hatch check fmt`.
- Run strict type checks with `hatch check types`.
- Check the declared dependencies with `hatch run deptry .`.

## Python and Django Conventions

- Support the Python and Django versions declared in `pyproject.toml`.
- Preserve strict typing and existing type annotations; production code is checked with mypy and Pyrefly.
- Follow the existing Ruff configuration, including a 120-character line limit.
- Read all `OTEL_*` Django settings exclusively through the accessors in `src/django_opentelemetry/features.py`; never call `getattr(settings, "OTEL_*", ...)` directly elsewhere.
- Depend only on `opentelemetry-api` and `opentelemetry-semantic-conventions` at runtime; the SDK is a test dependency.
- Use the constants of the stable `opentelemetry.semconv.attributes` modules for attribute names they define; never import `opentelemetry.semconv._incubating`, which has no stability guarantees.
- Follow the OpenTelemetry semantic conventions for span, metric, and attribute names whenever one exists.
- Code that needs an optional package must not be imported unless that package is installed.

## Testing Expectations

- Add or update focused tests for every behavior change.
- Assert on the emitted telemetry with the in-memory exporters from `tests/conftest.py`.
- Run the focused test file first, then the full suite before finishing.

## Change Scope

- Keep changes minimal and consistent with neighboring code.
- Use Conventional Commits for commit messages, such as `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, or `chore:`.
- Update `README.md` when a change affects documented behavior, public APIs, configuration, installation, or usage.
- Update `CHANGELOG.md` for user-visible changes that are not yet part of a published release.
