# 01 · Walking skeleton: one-command Docker, CI and security scans

Ticket: #2 · Phase 1

## What we built

The thinnest possible version of Kavach that still runs end to end:

- **Two services from one codebase.** `kavach` (the app: mock bank, consoles, customer app and later the
  voice gateway) and `kavach-risk` (the Risk Specialist agent, served over A2A from ticket 04). Today each
  only answers `/health`.
- **One Docker image, two commands.** `docker compose up --build` builds the image once and starts it
  twice with different commands.
- **CI on GitHub Actions.** Lint, tests and a Docker smoke test on every push and pull request, plus a
  separate security workflow.

A "walking skeleton" is a deliberate first step: before any feature exists, prove the whole path works
(code → tests → container → CI → security scans). Every later ticket then only adds features, never
plumbing.

## Repo layout

```
kavach/
├── src/kavach/            Python package (the "src layout" keeps tests honest: they import the
│   ├── app.py             installed package, not loose files)
│   ├── risk_service.py
│   ├── config.py          every setting, read from KAVACH_* environment variables
│   └── web/static/        HTML/CSS/JS served by the app (no front-end build step)
├── tests/                 pytest
├── docs/learn/            these learning notes, one per ticket
├── docs/adr/              architecture decision records
├── docs/agents/           config for the Matt Pocock engineering skills
├── GLOSSARY.md            the words we use; code and tickets must match it
├── Dockerfile, docker-compose.yml, .env.example
└── .github/workflows/     ci.yml and security.yml
```

## How it works

### Python project (uv)

`uv` manages Python, dependencies and the lockfile (`uv.lock`). The lockfile pins every transitive
dependency, so CI, Docker and your laptop install exactly the same versions.

- `uv sync` installs everything into `.venv`.
- `uv run <cmd>` runs a command inside that environment.
- `[project.scripts]` in `pyproject.toml` creates the `kavach` and `kavach-risk` commands.

We pin Python 3.12 because Google ADK and its dependencies are tested there; 3.14 (installed on the
laptop) is too new for some wheels.

### Configuration

`config.py` uses `pydantic-settings`: every field in `Settings` can be set with an environment variable
prefixed `KAVACH_` (for example `KAVACH_LIVE_MODEL`). A `.env` file is read automatically in local runs
and by Docker Compose. `.env` is git-ignored; `.env.example` documents every setting.

Secrets (`signing_key`, `twilio_auth_token`) are marked `repr=False` so they never appear if the settings
object is printed or logged.

### Docker

The `Dockerfile` has two stages:

1. **build**: copies the `uv` binary, installs dependencies from the lockfile (cached layer, so code
   changes rebuild in seconds), then installs our package.
2. **runtime**: a clean slim Python image that receives only the finished `.venv` and code. No compilers,
   no uv, no caches. It runs as a **non-root user** (`kavach`, uid 10001), so a compromise of the app
   cannot write to system paths.

`docker-compose.yml` starts two containers from that image:

| Service | Command | Port |
|---|---|---|
| `app` | `kavach` | 8080 |
| `risk` | `kavach-risk` | 8081 |

`app` waits until `risk` reports healthy. The app's SQLite data lives in a named volume (`kavach-data`)
so it survives restarts.

**Google credentials are mounted, never copied.** You run `gcloud auth application-default login` once on
your laptop. Compose mounts `~/.config/gcloud` read-only into the containers and points
`GOOGLE_APPLICATION_CREDENTIALS` at it. The image itself contains no secrets, so it is safe to push.

`GOOGLE_GENAI_USE_VERTEXAI=TRUE` tells the Google Gen AI SDK (used by ADK) to call Vertex AI in your
project instead of the AI Studio API.

### CI (`ci.yml`)

Two jobs on every push to `main` and every pull request:

1. **lint-and-test**: `ruff check`, `ruff format --check`, `pytest`.
2. **docker-build**: builds the image and starts it, failing if `/health` does not answer within 20 s.
   This catches "works on my machine" Dockerfile mistakes.

### Security scans (`security.yml`)

Four independent jobs, also nightly. Any high or critical finding fails the build:

| Job | Tool | Catches |
|---|---|---|
| Secret scan | gitleaks | API keys, tokens or passwords committed anywhere in git history |
| Dependency audit | pip-audit | Known CVEs in any locked Python dependency |
| Static analysis | semgrep (`p/python`, `p/security-audit`, `p/secrets`) | Insecure code patterns: injection, unsafe deserialisation, weak crypto |
| Container scan | trivy | OS and library CVEs inside the built image, plus misconfigurations in the Dockerfile, compose file and workflows |

Ruff also runs the `S` (flake8-bandit) security rules on every lint.

Before submission (ticket 13) we also run a full manual security audit of the codebase.

## How to verify

```bash
uv run pytest -q                 # 3 tests pass
docker compose up --build        # both services start
curl localhost:8080/health       # {"status":"ok","service":"kavach-app"}
curl localhost:8081/health       # {"status":"ok","service":"kavach-risk"}
docker compose exec app whoami   # kavach  (not root)
```

## Concepts to remember

- **Walking skeleton**: wire the whole delivery path first, then add features.
- **Lockfile**: the exact versions; commit it.
- **Multi-stage build**: build tools stay out of the image you ship.
- **Least privilege**: non-root container, read-only credential mount, `permissions: contents: read` in CI.
