# Contributing

## Development setup

```powershell
uv sync --python 3.12 --extra analysis
cd frontend; npm ci; cd ..
```

Run the service against a throwaway home directory:

```powershell
$env:XENARCH_HOME = "$env:TEMP\xenarch-dev"; $env:XENARCH_ALLOW_SAME_USER_MODE = '1'
uv run xenarch serve
cd frontend; npm run dev   # http://127.0.0.1:5173, proxies /api to :8765
```

## Checks (all must pass; CI runs the same)

```powershell
uv run ruff check xenarch tests
uv run mypy xenarch
uv run pytest -q
cd frontend; npm run lint; npm test; npm run build
gitleaks git --redact -c .gitleaks.toml
osv-scanner scan source --lockfile uv.lock --lockfile frontend/package-lock.json
```

## Rules

* Small English Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `refactor:`).
* Never commit secrets, samples (APK/EXE/DLL), VM images, databases or logs. Test fixtures must be
  generated at test time from harmless, self-written bytes (see `tests/conftest.py`).
* Dummy secrets in tests must contain `DUMMY`.
* Provider integrations must cite the official API source of every endpoint they call. No invented endpoints.
* Never claim a feature works before it is validated; update the status table in README.md and HANDOFF.md.
* Tests never call paid provider APIs; use `httpx.MockTransport`.
