# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases up to 0.0.3 are described in the [GitHub releases](https://github.com/hartungstenio/django-opentelemetry/releases).

## [Unreleased]

### Added

- Support for Django 6.1 and Python 3.14 and 3.15 (3.15 on Django 6.1 only).
- The package now ships the `py.typed` marker, so type checkers use its annotations.

### Changed

- **Breaking:** the Channels middleware records the messaging system in `messaging.system.name`, as the semantic conventions name it, in place of `messaging.system`. This applies to its spans and to its metrics.
- The `channels` extra now declares `asgiref`, which the Channels middleware imports directly.
