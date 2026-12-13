# GoSmart DICOM Compliance Kit (`gosmart-dck`)

> # PROJECT UNDER DEVELOPMENT
> Please look in the `dev` branch for work in progress.
> 

A Python toolkit and service for DICOM compliance validation and verification,
built with **Python 3.14** and **FastAPI**, integrating with the GoSmart
Dictionary Service REST APIs.

---

## Documentation

User-facing documentation is built with [Zensical](https://zensical.org/).

### Read the Documentation Locally (Zensical)

```bash
uv sync --group docs
cd docs/zensical
uv run --group docs zensical serve        # live preview at http://127.0.0.1:8000 (or run ./preview.sh)
```

To produce a static production build into `docs/zensical/site/`:

```bash
cd docs/zensical
uv run --group docs zensical build --strict --clean
```

---

## Quick Start

### Local Development (`uv`)

```bash
uv sync --group dev --group docs
uv run uvicorn gosmart_dck.main:app --reload
```

### Docker (`./docker/`)

Build and run locally with Docker or Docker Compose (see [Docker Support & Release Guide](./docker/README.md) for multi-arch `linux/amd64` & `linux/arm64` release instructions):

```powershell
# Windows 11 (PowerShell 7)
./docker/release.ps1 -Load
```

```bash
# Linux / macOS (Bash)
./docker/release.sh --load
```

```bash
docker compose -f docker/docker-compose.yaml up --build
```

---

## Development & Repository Reference

### Tests & Linting Gates

```bash
# Self-contained unit tests
uv run pytest tests/unit --verbose

# Code quality checks
uv run ruff check .
uv run ruff format --check .
```

### In-Repo Engineering & Regulatory Resources

- [Zensical Documentation Guide](./docs/zensical/README.md)
- [Design Controls & Regulatory Specifications](./docs/design/README.md)
- [Changelog](./ChangeLog.md)
- [Agent Instructions](./AGENTS.md)
