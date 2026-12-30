# Development checks

## Run locally with Docker

Run these commands from the repository root with Docker running in Linux
container mode. Each check starts a disposable Python 3.14.10 container as
the unprivileged user `nobody`, installs its dependencies there, and mounts
the checkout read-only. The unit and Home Assistant tests use temporary Linux
files to exercise actual file and directory permission failures. The watcher
unit test also verifies recovery when permissions are restored without a write.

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

docker_test 'python -m pip install -r requirements-lint.txt && python -m ruff check custom_components tests'
docker_test 'python -m pip install -r requirements-lint.txt && python -m ruff format --check custom_components tests'
docker_test 'python -m pip install -r requirements-test.txt && python -m pytest -ra tests/test_monitor.py'
docker_test 'bash scripts/install-ha-test-deps.sh && python -m pytest -ra --asyncio-mode=auto -o asyncio_default_fixture_loop_scope=function tests/test_ha_integration.py'
docker_test 'bash scripts/install-ha-test-deps.sh -r requirements-typecheck.txt && python -m mypy'
```

Ruff **0.17.8** checks lint, import order and formatting. Pytest **9.2.0**
runs the parser, model and Linux inotify watcher cases with asyncinotify
**4.4.4**. The integration job uses Core and the official pytest-homeassistant
plugin, both **2026.12.2**, and pytest-asyncio **1.5.0** via the plugin. The
shared installer extracts the constraints bundled with the pinned Core wheel
and runs `pip check` after installation.
The integration command enables asyncio auto mode for the official plugin's
asynchronous fixtures.

The integration smoke scenario boots Core with a temporary configuration
and synthetic status file. It exercises config and options flows, real file
watches, discovery, disconnection and reconnection, source-port normalization,
stale-status recovery, UNDEF filtering and registry cleanup, device identity
across reload, and watcher and timer cleanup on unload.

## Enable the local pre-commit hook

Run this once per clone from the repository root.

```bash
git config --local core.hooksPath .githooks
```

The hook checks staged whitespace with Git. When the integration, tests, or
Ruff configuration changes, it runs Ruff lint and formatting checks on the
staged snapshot in a disposable Python 3.14.10 Linux container. Start Docker
before committing those changes. The hook leaves the index and working files
as they are. Run `git hook run pre-commit` to check staged changes manually.
Use the Docker commands above to check the current worktree and run tests.

## Validate Marketplace metadata

Hassfest can run locally using Home Assistant's official validator for the
tested Core version. The image runs as Linux x86-64, so ARM64 hosts need
Docker's x86-64 emulation.

```bash
docker run --rm --platform linux/amd64 \
    --mount "type=bind,source=$PWD,target=/github/workspace,readonly" \
    ghcr.io/home-assistant/hassfest:2026.12.2
```

The Marketplace action checks the repository on GitHub, including its
description, topics, Issues setting, and license. Catalog submission needs
passing Hassfest and Marketplace jobs and a full GitHub release. See the
[catalog guide](https://contributors.home-assistant.io/marketplace/guides/catalog/).

## Run and review CI

The **CI** workflow runs Ruff lint and formatting, both Pytest suites, and
strict mypy on `ubuntu-latest` with Python 3.14.10. The type check uses
mypy 2.4.1, matching Core 2026.12.2, and checks the runtime integration.
The unit-test step runs as the regular Ubuntu runner user and fails before
invoking Pytest if its effective UID is 0.
Hassfest and Marketplace validation run as separate jobs. The workflow starts
on pushes to `feat/initial-release` and `main`, and on pull requests targeting
`main`. Open **Actions → CI** or the pull request's **Checks** tab for the job
logs.

Once the workflow is present on the default branch, users with write access
can select **Actions → CI → Run workflow** and choose a branch. See the
[GitHub instructions for manual runs](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).

## Run and review CodeQL

The separate **CodeQL** workflow uses GitHub's advanced setup to scan Python
with `build-mode: none`. It runs on pushes to `feat/initial-release` and `main`,
on pull requests targeting `main`, and every Monday at 04:23 UTC. Scheduled
and manual runs become available once the workflow is on the default branch.
To start a manual run, open **Actions → CodeQL → Run workflow**. View results
under **Security → Code scanning**.

The workflow uses `contents: read` for checkout and `security-events: write`
to upload results. The existing weekly GitHub Actions Dependabot configuration
maintains the SHA pins and version comments. GitHub blocks advanced-workflow
uploads while CodeQL default setup is enabled. See the
[advanced setup guide](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configuring-advanced-setup-for-code-scanning).

Validate workflow syntax locally with
`actionlint .github/workflows/codeql.yaml`.

## Initial release verification

On Linux ARM64 Docker with Python 3.14.10, Ruff lint and formatting passed,
strict mypy found zero issues in ten runtime modules, and all 22 unit tests
and four Home Assistant tests passed as `nobody`. The constrained install
passed `pip check`. The smoke test reported six warnings from Home Assistant's HTTP
code and its dependencies. Hassfest 2026.12.2 also passed in Linux x86-64 Docker.
The Marketplace job needs the workflow's GitHub token and access to the
remote repository.

## Earlier v0.1.0 verification

Executed in a temporary Linux x86_64 environment as an unprivileged user.
The environment matches the user's Core, Python and asyncinotify versions,
but is not the official ARM64 Home Assistant Container image.

- Home Assistant Core **2026.12.2**
- Python **3.14.10**
- asyncinotify **4.4.4**
- Core installed with its shipped package constraints; no dependency
  substitutions. Dependency compatibility check passed.
- All 19 parser/model/watcher tests passed on Python 3.14.10; the earlier
  14-test suite also passed on Python 3.12.16.
- Address normalization tests include IPv4 endpoints, bare IPv6, bracketed
  IPv6 endpoints and newer transport prefixes, as well as missing/invalid
  endpoints. Session identity and traffic rates survive endpoint changes,
  and a new connection timestamp resets rate calculation.
- The real HA config flow returned distinct field errors for relative/invalid
  paths, missing files, malformed status, actual file read permission denial
  (mode 000), actual parent directory watch denial (mode 111), simulated I/O
  error and simulated inotify resource exhaustion. Both English and Ukrainian
  backend translation keys were loaded by HA. The same flow succeeded after
  correcting the path and permissions.
- The HA smoke test additionally verified that changing only the source
  port leaves the Real address entity state, attributes, last_changed and
  last_updated unchanged. A changed IP is reported; rates remain valid.
- Undefined Common Name records are ignored in client and routing tables;
  the Username marker and valid names beginning with `UNDEF:` remain valid.
  The actual HA smoke test verified that an undefined-only snapshot stays
  fresh with zero monitored clients, and that setup removes the persisted
  placeholder name, its device and its enabled and disabled registry entities
  while preserving the other devices and entities.
- On Core 2026.12.2, the server is pre-registered and clients are linked
  using its registry UUID (`via_device_id`). The real HA smoke test verifies
  initial and dynamically discovered clients, stable server/client device IDs
  and links across reload, and no deprecation warnings from this integration.
  The older DeviceInfo API fallback was retained, but was not retested in this
  revision.
- All seven existing HA smoke scenarios passed: config flow and entities,
  disconnected client, new client discovery, stale deadline, recovery/reload,
  options flow, and watcher/timer cleanup on unload.
- The temporary inotify access check is closed immediately, and normal runtime
  behavior remains event-driven.
- The user's Raspberry Pi deployment succeeded with the earlier build and
  status directory. The latest code changes were tested on Linux x86_64, not
  the live ARM64 instance. Home Assistant's unrelated network integration
  reported an interface-enumeration permissions warning in the test sandbox;
  all OpenVPN Monitor smoke scenarios passed. Incremental Pi resource
  consumption remains to be measured.

## Earlier development environments

Executed locally in a temporary Linux x86_64 environment, not on the user's Raspberry Pi.

- Python 3.12.16 + asyncinotify 4.4.4: 14 parser/model/watcher unit tests passed.
- Real inotify tests cover open-file writes without close, atomic replacement,
  deletion/recreation, unrelated file events, idle reads and malformed partial
  snapshots.
- Home Assistant Core 2025.11.3 + Python 3.13.5: real config flow and entity
  smoke test passed, including dynamic discovery, disconnection, stale
  deadline, recovery, reload with persisted identities, options flow and
  task/timer cleanup on unload. This was a minimal Core installation with
  lru-dict 1.4.1 substituted for the pinned 1.3.0 (missing Python headers for
  source build), and pycares 4.11.0 selected to match aiodns. This is not the
  official HA Container image.
- User's exact HA release, ARM64 container, production log permissions and
  behavior after actual OpenVPN restart must still be checked during deployment.
- The standalone predecessor was tested by the user on Raspberry Pi 4
  (17.95 MiB, 0% instantaneous idle CPU). The HA custom component's incremental
  memory and CPU have not been measured on Pi.
