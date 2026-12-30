# Development and testing

## Local checks

Run from the repository root with Docker in Linux container mode.
Checks use Python 3.14.10, a read-only checkout and an unprivileged user
to test real file and directory permission errors. No local Python
installation or virtual environment is required.

```bash
docker_test() {
    docker run --rm --user nobody \
        --env HOME=/tmp \
        --env PIP_USER=1 \
        --env PYTHONDONTWRITEBYTECODE=1 \
        --env RUFF_NO_CACHE=true \
        --env MYPY_CACHE_DIR=/tmp/mypy-cache \
        --env 'PYTEST_ADDOPTS=-o cache_dir=/tmp/pytest-cache' \
        --mount "type=bind,source=$PWD,target=/repo,readonly" \
        --workdir /repo python:3.14.10-slim bash -ec "$1"
}

# Lint and formatting
docker_test 'python -m pip install -r requirements-lint.txt && python -m ruff check custom_components tests && python -m ruff format --check custom_components tests'

# Unit tests
docker_test 'python -m pip install -r requirements-test.txt && python -m pytest -ra tests/test_monitor.py'

# Home Assistant integration tests
docker_test 'bash scripts/install-ha-test-deps.sh && python -m pytest -ra --asyncio-mode=auto -o asyncio_default_fixture_loop_scope=function tests/test_ha_integration.py'

# Strict type checking
docker_test 'bash scripts/install-ha-test-deps.sh -r requirements-typecheck.txt && python -m mypy'
```

The test environment targets Home Assistant Core 2026.12.2. Dependencies
are defined in the requirements files. The shared installer applies
Home Assistant's package constraints and runs `pip check`.

The unit tests cover parsing, models, and Linux inotify. The integration
tests use Home Assistant Core and the official pytest-homeassistant plugin
with synthetic status files to verify configuration, client discovery,
connection state, recovery, persistence, and cleanup.

## Pre-commit hook

Enable once per clone:

```bash
git config --local core.hooksPath .githooks
```

The hook checks staged whitespace, lint, and formatting without modifying
the index or working files. Docker must be running for Python checks.
To check staged changes manually:

```bash
git hook run pre-commit
```

## Marketplace validation

Run the Home Assistant Hassfest validator:

```bash
docker run --rm --platform linux/amd64 \
    --mount "type=bind,source=$PWD,target=/github/workspace,readonly" \
    ghcr.io/home-assistant/hassfest:2026.12.2
```

ARM64 hosts require Docker's x86-64 emulation for this image.
Marketplace validation runs in GitHub Actions and requires access to
the GitHub repository.

## GitHub Actions

- **CI:** lint, formatting, unit tests, integration tests, strict typing,
  Hassfest, and Marketplace validation.
- **CodeQL:** Python security analysis on pull requests and weekly on the
  default branch. Documentation-only and artwork-only changes may be
  excluded by workflow path filters.

Workflows run for pull requests targeting `main` according to their
configured triggers. Manual runs are available once the workflow is on
the default branch. Review results under **Actions**, the pull request's
**Checks** tab, or **Security → Code scanning** for CodeQL.

Validate workflow syntax with:

```bash
actionlint
```

## References

- [Home Assistant testing guide](https://contributors.home-assistant.io/marketplace/guides/testing/)
- [Marketplace catalog requirements](https://contributors.home-assistant.io/marketplace/guides/catalog/)
- [CodeQL advanced setup](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configuring-advanced-setup-for-code-scanning)
