# GoSmart DICOM Compliance Kit (`gosmart-dck`)

> # PROJECT UNDER DEVELOPMENT
> Please look in the `dev` branch for work in progress.

A Python development toolkit and service for DICOM compliance validation and image quality verification, built with **Python 3.14** and **FastAPI**, integrating with the GoSmart Dictionary Service REST APIs.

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

### Local Development (`uv`)

```bash
uv sync --group dev --group docs
uv run uvicorn gosmart_dck.main:app --reload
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
- [License (Apache-2.0)](./LICENSE)

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](./LICENSE) (`Apache-2.0`). <https://gosmart.health>

Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied. See the [LICENSE](./LICENSE) file for the specific language governing permissions and limitations under the License.
