# GoSmart DICOM Compliance Kit (`gosmart-dck`)

> # PROJECT UNDER DEVELOPMENT
> Please look in the `dev` branch for work in progress.

A Python development toolkit and service for DICOM compliance validation and image quality verification, built with **Python 3.14**, **FastAPI**, **Pykka**, **`pydicom`**, **NumPy**, and **`structlog`**, integrating with the GoSmart Dictionary Service REST APIs.

> [!WARNING]
> **Development Tool Only — Not Intended for Clinical Production or Public Network Exposure**
>
> - **Non-Clinical Intended Use:** `gosmart-dck` is strictly a software development, interoperability testing, and engineering QA tool. It is **not intended for clinical production use**, clinical diagnostic interpretation, or patient care decisions.
> - **Non-Public Endpoint Boundary:** This service is **not intended to be serviced on a public network endpoint** (though the developer cannot technically enforce how downstream operators deploy it).
> - **No Built-In Inbound API Auth:** Inbound REST API authentication, authorization, TLS termination, and perimeter rate limiting are **outside of this project's scope** and are expected to be provided externally via a reverse web proxy such as **LiteSpeed** or **Nginx** whenever deployed beyond `127.0.0.1`.
> - **PHI Caution:** Never upload or process unredacted Protected Health Information (PHI) on untrusted or publicly reachable hosts.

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

### Peer Repository Prerequisite (`gosmart-models`)

During active development, shared GoSmart Dictionary Service REST contract models (`models.dictionary`) live in the sibling [`gosmart-models`](https://github.com/gosmart-health/gosmart-models) repository and are referenced via an editable local path (`../gosmart-models/python` in `pyproject.toml`). Clone both repositories as peers under the same parent directory:

```bash
git clone https://github.com/gosmart-health/gosmart-models.git ../gosmart-models
```

### Local Development (`uv`)

```bash
uv sync --group dev --group docs
uv run uvicorn gosmart_dck.main:app --reload
```

---

## Development & Repository Reference

### Tests, Type Checking & Linting Gates

```bash
# Self-contained unit tests
uv run pytest tests/unit --verbose

# Code quality and static type checks
uv run ruff check .
uv run ruff format --check .
uv run pyrefly check
```

### Runtime CycloneDX SBOM & Vulnerability Audit

CI automatically generates a CycloneDX runtime SBOM (`sbom-cyclonedx.json`) and runs `pip-audit` via [`.github/workflows/ci.yml`](./.github/workflows/ci.yml). To run these locally:

```bash
# Generate a runtime-only CycloneDX JSON SBOM
UV_PROJECT_ENVIRONMENT=.venv-runtime uv sync --locked --no-dev
uv run cyclonedx-py environment --pyproject pyproject.toml --output-format JSON -o sbom-cyclonedx.json .venv-runtime
rm -rf .venv-runtime

# Audit locked runtime dependencies for known CVEs
uv export --frozen --no-dev --no-emit-project --no-emit-local -o requirements.runtime.txt
uv run pip-audit -r requirements.runtime.txt --disable-pip --no-deps
rm -f requirements.runtime.txt
```

### In-Repo Engineering & Regulatory Resources

- [Zensical Documentation Guide](./docs/zensical/README.md)
- [Design Controls & Regulatory Specifications](./docs/design/README.md)
- [Changelog](./ChangeLog.md)
- [Agent Instructions](./AGENTS.md)
- [License (Apache-2.0)](./LICENSE)

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](./LICENSE) (`Apache-2.0`). <https://gosmart.health>

Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied. See the [LICENSE](./LICENSE) file for the specific language governing permissions and limitations under the License.
