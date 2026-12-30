# Changelog

All notable changes to this package are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-30

First release.

### Added

- `TempMailCheck` client with `check()`, `check_domain()`, `bulk()`, `bulk_status()` and `account()`.
  No runtime dependencies; Python 3.8 and later.
- Typed results (`CheckResult`, `DomainResult`, `BulkJob`, `Account`) that keep unknown fields in
  `.extra` and the full body in `.raw`.
- Exceptions: `TempMailCheckError`, `InvalidKeyError`, `LimitReachedError`, `RateLimitedError` (with
  `retry_after`), `ServerError`, `NetworkError` and `TimeoutError`. A 422 is returned as an `invalid` result.
- `is_allowed()` fail-open helper returning a `Decision`.
- `AsyncTempMailCheck`, which runs the client in a worker thread.
- `tempmailcheck.django.validate_not_disposable` for Django forms, models and Django REST framework, with
  per-address caching.

[1.0.0]: https://github.com/TempMailCheck-com/tempmailcheck-python/releases/tag/v1.0.0
