# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases up to 0.0.3 are described in the [GitHub releases](https://github.com/hartungstenio/django-opentelemetry/releases).

## [Unreleased]

### Added

- Support for Django 6.1 and Python 3.14 and 3.15 (3.15 on Django 6.1 only).
- The package now ships the `py.typed` marker, so type checkers use its annotations.
- `django_opentelemetry.commands.OTelCommandMixin`, which runs a management command inside a span named after the command, following the semantic conventions for CLI programs (`process.command_args`, `process.executable.name`, `process.exit.code`, `process.pid`, and `error.type` on failure). The starting attributes can be changed by overriding `get_otel_span_attributes`.

### Changed

- The `channels` extra now declares `asgiref`, which the Channels middleware imports directly.
