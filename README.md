# GoSmart DICOM Compliance Kit (`gosmart-dck`)

> # PROJECT UNDER DEVELOPMENT
> Please look in the `dev` branch for work in progress.

A Python development toolkit and service for DICOM compliance validation and image quality verification, built with **Python 3.14**, **FastAPI**, **Pykka**, **`pydicom`** (with native permissive plugins for **RLE**, **JPEG**, **JPEG-LS**, **JPEG 2000**, and **HTJ2K** decompression), **NumPy**, and **`structlog`**, integrating with the GoSmart Dictionary Service REST APIs.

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

### Shared Dictionary Contract Package (`gosmart-models`)

Shared GoSmart Dictionary Service REST contract models (`models.dictionary`) live in the sibling [`gosmart-models`](https://github.com/gosmart-health/gosmart-models) repository and are installed automatically via `uv` from the `main` branch (`subdirectory = "python"` in `pyproject.toml`).

### Local Development (`uv`)

```bash
uv sync --group dev --group docs
uv run uvicorn gosmart_dck.main:app --reload
```

### Command-Line Interface (`gosmart-dck`)

Run DICOM compliance validations directly from the terminal via `gosmart-dck` (or `python -m gosmart_dck`). The CLI prints a zero-PHI Rich diagnosis summary plus Rust/GCC-style compiler diagnostics (including a zero-PHI `reason:` line that identifies defining module names, inactive conditional modules, and attribute/module retirement status for out-of-IOD tags) to the console, saves a plain-text diagnostic log (`gosmart_dck_diagnostics.log` or `--diagnostic-log`), and writes three RFC 4180 CSV reports per validated file named `{sop_uid}.{status}.iod.csv`, `{sop_uid}.{status}.element.csv`, and `{sop_uid}.{status}.pixel.csv` (where `{status}` is `ok`, `warn`, or `error`; falls back to the sanitized file stem when `SOPInstanceUID` is absent):

> [!IMPORTANT]
> An active **GoSmart Dictionary Service** (`GOSMART_DCK_DICTIONARY_BASE_URL`, default `https://ds.gosmart.health`) is **required** at runtime for both the CLI and REST API. If the service is unreachable or returns an error, `gosmart-dck` fails fast without degraded fallback (`DictionaryServiceError`, CLI exit code `1`, REST API HTTP `503`).

```bash
# 1. Minimum use case: validate a single DICOM file and save CSV reports into current CWD
uv run gosmart-dck ./synthetic_01.dcm

# 2. Scan an input folder recursively (skips hidden .* files and hidden directories) and save CSVs to -o
uv run gosmart-dck -i ./dicom_folder -o ./reports_out

# 3. Equivalent long options and common flags
uv run gosmart-dck --input-folder ./dicom_folder --output-folder ./reports_out --no-recursive --verbose
uv run python -m gosmart_dck ./synthetic_01.dcm -o ./reports_out --diagnostic-log ./custom_diag.log
```

Key CLI options:

| Option | Default | Description |
| :--- | :--- | :--- |
| `FILE` *(positional)* | *(none)* | Single DICOM file path to validate (outputs CSVs into current `CWD` unless `-o` is provided) |
| `-i`, `--input-folder` | *(none)* | Folder to scan for files (processes all non-hidden regular files without DICOM pre-filtering; skips hidden `.*` files and directories) |
| `-o`, `--output-folder` | Current `CWD` | Directory to save `{sop_uid}.{status}.{iod,element,pixel}.csv` and `gosmart_dck_diagnostics.log` (created automatically if absent) |
| `--diagnostic-log` | `<output-folder>/gosmart_dck_diagnostics.log` | Override path for the plain-text compiler-style diagnostic log |
| `--recursive` / `--no-recursive` | `--recursive` | Recurse into subdirectories when using `-i` / `--input-folder` |
| `--redact-phi` / `--no-redact-phi` | `GOSMART_DCK_REDACT_PHI` (`true`) | Mask PS3.15 PHI values as `[REDACTED]` in `element.csv` output |
| `--evaluate-pixels` / `--no-evaluate-pixels` | `--evaluate-pixels` | Run Stage 4 pixel decoding and `ImageQualityGate` checks |
| `--dictionary-url` | `GOSMART_DCK_DICTIONARY_BASE_URL` | Override the GoSmart Dictionary Service base URL (required active service) |
| `--patient-name-policy` | `GOSMART_DCK_PATIENT_NAME_POLICY` (`standard`) | Override `(0010,0010)` `PatientName` validation policy (`standard` PS3.5 syntax only + `info[PN_EXTENDED_CHECK_SKIPPED]` in console/log/`element.csv`, or `strict` requiring `Family^Given`, Ideographic, and Phonetic groups) |
| `-v`, `--verbose` | `false` | Show all console compiler diagnostics (untruncated) and expanded per-file findings |
| `--version` | — | Show `gosmart-dck` version and exit |

Exit codes: `0` when all validated files are `ok` or `warn` (or when an input folder has no eligible files), `1` when one or more files have status `error` or the GoSmart Dictionary Service is unreachable, and `2` on invalid CLI arguments or missing paths.

### Unified Validation REST API (`/api/v1/validate`)

`gosmart-dck` exposes a unified validation interface supporting `multipart/form-data` DICOM file streams, local `file://` / sandboxed filesystem paths, remote `http(s)://` download URIs, or combined submissions in a single request. Tracked in-memory `pydicom.Dataset` objects and inline UTF-8 CSV report strings (`iod_csv`, `element_csv`, `pixel_csv`) are managed ephemerally by `StorageManager` without exposing local filesystem paths:

```bash
# 1. Multipart DICOM file stream upload(s)
curl -X POST http://127.0.0.1:8082/api/v1/validate \
  -F "files=@./synthetic_01.dcm" \
  -F "files=@./synthetic_02.dcm"

# 2. JSON array of local file:// paths (inside GOSMART_DCK_ALLOWED_INPUT_DIRS) and/or remote HTTP(S) URIs
curl -X POST http://127.0.0.1:8082/api/v1/validate \
  -H "Content-Type: application/json" \
  -d '{"uris": ["file:///path/to/allowed/synthetic_01.dcm", "https://fixtures.internal/ct_02.dcm"]}'

# 3. Combined multipart upload + URI list in a single call
curl -X POST http://127.0.0.1:8082/api/v1/validate \
  -F "files=@./synthetic_01.dcm" \
  -F 'uris=["https://fixtures.internal/ct_02.dcm"]'

# 4. Poll / retrieve run status and inline CSV streams, or explicitly purge a run
curl http://127.0.0.1:8082/api/v1/validate/{run_id}
curl -X DELETE http://127.0.0.1:8082/api/v1/validate/{run_id}
```

Key `GOSMART_DCK_*` ingest, dictionary, validation & ephemeral storage environment variables:

| Environment Variable | Default | Description |
| :--- | :--- | :--- |
| `GOSMART_DCK_DICTIONARY_BASE_URL` | `https://ds.gosmart.health` | Required active GoSmart Dictionary Service REST base URL |
| `GOSMART_DCK_DICTIONARY_API_KEY` | *(unset)* | Optional outbound API key (`gs_dict_*`) or Bearer token (`SecretStr`) |
| `GOSMART_DCK_PATIENT_NAME_POLICY` | `standard` | `(0010,0010)` policy: `standard` (PS3.5 syntax only + `info[PN_EXTENDED_CHECK_SKIPPED]` in console/log/`element.csv`) or `strict` (requires `Family^Given`, Ideographic & Phonetic groups); overridable per CLI run via `--patient-name-policy` and per `/api/v1/validate` request via `patient_name_policy` |
| `GOSMART_DCK_REDACT_PHI` | `true` | Mask PS3.15 PHI values as `[REDACTED]` in `element.csv` |
| `GOSMART_DCK_ALLOWED_INPUT_DIRS` | `.` | Allowlisted local directory roots for local paths and `file://` URIs |
| `GOSMART_DCK_ALLOW_REMOTE_URIS` | `true` | Allow `http://` and `https://` remote DICOM URI downloads |
| `GOSMART_DCK_ALLOWED_REMOTE_HOSTS` | *(empty)* | Optional comma-separated/JSON hostname allowlist for remote URI fetches |
| `GOSMART_DCK_URI_FETCH_TIMEOUT_SEC` | `30.0` | HTTP timeout (seconds) for remote URI downloads |
| `GOSMART_DCK_MAX_UPLOAD_MB` | `512` | Maximum per-item DICOM upload or remote download size (MiB) |
| `GOSMART_DCK_MAX_FILES_PER_REQUEST` | `64` | Maximum total files + URIs accepted in a single `/api/v1/validate` call |
| `GOSMART_DCK_STORAGE_TTL_SEC` | `3600` | Ephemeral `StorageManager` TTL (seconds) before automatic purge |
| `GOSMART_DCK_STORAGE_MAX_ITEMS` | `512` | Maximum tracked items retained in `StorageManager` |
| `GOSMART_DCK_STORAGE_MAX_MEMORY_MB` | `1024` | Maximum aggregate in-memory dataset + CSV footprint (MiB) |
| `GOSMART_DCK_RELEASE_DATASET_AFTER_ANALYSIS` | `false` | Release in-memory `pydicom.Dataset` immediately after inline CSV generation |

---

## Development & Repository Reference

### Tests, Type Checking & Linting Gates

```bash
# Self-contained offline unit tests
uv run pytest tests/unit --verbose

# Live integration tests against permanent GoSmart sample fixtures & ds.gosmart.health
uv run pytest tests/integration --verbose

# Generate persistent Core + Extended MR DICOM failure fixtures in ./tmp/dicom-failure-fixtures/
uv run python -m tests.harness.mr_failure_generator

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
uv export --frozen --no-dev --no-emit-project --no-emit-local --no-emit-package gosmart-models -o requirements.runtime.txt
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
