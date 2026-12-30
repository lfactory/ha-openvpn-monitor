Project requirements

## Python and Home Assistant

- Use Python 3.14 or later.
- Follow official Home Assistant integration and Marketplace guidelines.
- Use standard Home Assistant APIs and built-in functionality whenever possible.
- Avoid deprecated APIs.
- Use strict type annotations and mypy.
- Avoid unnecessary third-party dependencies.

## Code quality

- Follow DRY, KISS and SRP principles.
- Prefer simple, readable and maintainable code.
- Avoid unnecessary abstractions, wrappers and inheritance.
- Do not increase complexity solely to satisfy design patterns.
- Preserve existing behavior unless a change is explicitly requested.
- Consider CPU, memory, filesystem and database usage.
- Prefer event-driven mechanisms over polling.

## Testing

- Use Ruff for linting and formatting.
- Use Pytest for testing.
- Run local Python checks and tests inside Docker.
- Run unit tests as an unprivileged user.
- Do not install Python packages or create virtual environments on the host.
- Preserve existing test coverage.
- Add regression tests for bug fixes.
- Test Linux-specific functionality on Linux.
- Use synthetic data in tests.
- Run all relevant checks after making changes.
- Report failed or skipped tests and explain any warnings.

## CI/CD

- Use GitHub Actions for automated checks and tests.
- Pin all GitHub Actions to full commit SHAs with version comments.
- Use least-privilege workflow permissions.
- Use Dependabot for GitHub Actions updates.
- Keep CI and documented local checks consistent.

## Git workflow

- Never work directly on the main branch.
- Use conventional branch prefixes: feat/, fix/, refactor/, chore/, docs/.
- Follow Conventional Commits.
- When suggesting a commit message for changes that Codex materially
  contributed to, include the following co-author trailer:
  `Co-authored-by: Codex <codex@openai.com>`.
- Do not stage, commit, push, merge, tag or publish without explicit approval.
- Do not change the integration version without approval.

## Development workflow

- Explain significant architectural changes before implementing them.
- Keep changes focused on the requested task.
- Update documentation when behavior or development procedures change.
- Prefer official documentation over third-party examples.
- Report changes, verification results and remaining risks.
