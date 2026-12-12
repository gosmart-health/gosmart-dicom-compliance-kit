# GoSmart DICOM Compliance Kit

**GoSmart DICOM Compliance Kit (`gosmart-dck`)** is a local-first Python 3.14 toolkit and REST service for **DICOM compliance validation and image quality verification**. Built with **FastAPI**, **Pykka**, **`pydicom`**, **NumPy**, and **`structlog`**, it helps medical imaging engineers, interoperability teams, and QA pipelines inspect DICOM objects quickly and deterministically without managing a local standards database.

!!! warning "Development & QA Tool Only — Not for Clinical Production or Public Exposure"
    - **Non-Clinical Intended Use:** `gosmart-dck` is strictly a software development, interoperability testing, and engineering QA tool. It is **not intended for clinical production use**, clinical diagnosis, or patient care decisions.
    - **Non-Public Endpoint Boundary:** The service binds to `127.0.0.1` by default and is **not intended to be exposed on a public network endpoint**.
    - **External Security Perimeter:** Inbound API authentication, authorization, TLS termination, and rate limiting are outside the scope of `gosmart-dck` and must be provided externally by a reverse web proxy (such as **LiteSpeed** or **Nginx**) whenever deployed beyond localhost.
    - **PHI Governance:** Never upload or process unredacted Protected Health Information (PHI) on untrusted or publicly reachable hosts.

---

## What It Does

`gosmart-dck` validates DICOM instances across structural, semantic, and pixel-integrity dimensions while integrating with the **GoSmart Dictionary Service REST API** for authoritative DICOM standard definitions (zero direct database coupling). It can run either as a standalone local FastAPI service or as an importable Python package inside host applications such as **GoSmart Graphite**.

### Core Capabilities

| Capability | Description |
| :--- | :--- |
| **Unified Multi-Modal Ingest** | Submit DICOM data via `multipart/form-data` uploads, sandboxed local `file://` / filesystem paths, remote `http(s)://` download URIs, or mixed batches in a single `POST /api/v1/validate` request. |
| **Resilient Best-Effort Parsing** | Pre-inspects the 128-byte Part-10 preamble and `"DICM"` prefix. Missing headers emit a warning while intact headerless datasets continue via `pydicom` (`force=True`); individual item errors are isolated without aborting the rest of a batch. |
| **CIOD, Module & Macro Conformance** | Resolves SOP Class Information Object Definitions (IODs), Modules (`M`, `C`, `U`), Functional Group Macros, and nested Attribute Macros against the GoSmart Dictionary Service. |
| **Data Element & Terminology Verification** | Recursively checks Requirement Types (`1`, `1C`, `2`, `2C`, `3`), Value Representations (`VR`), Value Multiplicity (`VM`), length/padding, character sets, Context Groups (`CID`), Private Creator reservations, and configurable PS3.15 PHI redaction. |
| **Deterministic `ImageQualityGate`** | Streams uncompressed and compressed pixel bitstreams frame-by-frame (RLE, JPEG Baseline/Extended/Lossless/SV1, JPEG-LS, JPEG 2000, and HTJ2K via permissive native plugins) and runs sub-millisecond vectorized NumPy checks for rail/flat-field (`ALL_BLACK`, `ALL_WHITE`, `UNIFORM_GRAY`), structural (`WHITE_NOISE`, `HORIZONTAL_SYNC_ERROR`), and 3-channel color (`PLANAR_CONFIG_MISMATCH`, YBR/RGB mismatch, channel swap) defects. |
| **Ephemeral Memory & Inline CSV Results** | Tracks parsed `pydicom.Dataset` objects and UTF-8 RFC 4180 CSV report streams (`iod_csv`, `element_csv`, `pixel_csv`) in a thread-safe, TTL- and memory-bounded `StorageManager`. CSV streams are returned inline in JSON responses rather than exposing local file paths. |

```mermaid
flowchart LR
    Client["Client / QA Pipeline"] -->|"POST /api/v1/validate\n(multipart files &/or URIs)"| API["FastAPI Router"]
    API --> Ingest["DicomIngestService\n(Sandbox + HTTP Fetch + pydicom)"]
    Ingest --> Storage["StorageManager\n(In-Memory Dataset + Inline CSVs)"]
    API --> Pipeline["ComplianceValidator\n(Part-10 -> IOD -> Elements -> Pixel Gate)"]
    Pipeline <-->|"Cached REST Lookups"| Dict["GoSmart Dictionary Service"]
    Pipeline -->|"RFC 4180 CSV Streams"| Storage
    Storage -->|"GET / DELETE /api/v1/validate/{run_id}"| API
```

!!! note "Active Development Status"
    `gosmart-dck` (`v0.1.1`) implements the unified `/api/v1/validate` ingest API, path sandboxing, best-effort `pydicom` loader, 4-stage compliance pipeline (Part-10, Composite IOD/Macros, Data Elements/CID/PHI redaction, and `ImageQualityGate` pixel verification), inline RFC 4180 CSV report stream generation (`iod_csv`, `element_csv`, `pixel_csv`), and ephemeral `StorageManager`.

---

## Getting Started

### Prerequisites

- **Python 3.14+**
- **[`uv`](https://docs.astral.sh/uv/)** for environment and dependency management
- **Peer repository `gosmart-models`:** During active development, shared GoSmart Dictionary Service contract models (`models.dictionary`) live in the sibling repository [`gosmart-models`](https://github.com/gosmart-health/gosmart-models) referenced at `../gosmart-models/python` in `pyproject.toml`.

### 1. Clone and Install Dependencies

Clone both repositories into the same parent workspace directory and synchronize the virtual environment with `uv`:

```bash
git clone https://github.com/gosmart-health/gosmart-models.git
git clone https://github.com/gosmart-health/gosmart-dicom-compliance-kit.git

cd gosmart-dicom-compliance-kit
uv sync --group dev --group docs
```

### 2. Configure the Environment (Optional)

All runtime settings use Pydantic v2 (`pydantic-settings`) with the `GOSMART_DCK_` prefix and 
optional `.env` loading from the project root. Defaults are safe for local development 
(`127.0.0.1:8082`, PHI redaction enabled, current working directory sandboxed for local file paths).

>! Get the GoSmart Dictionary Service API key from [https://ds.gosmart.health](https://ds.gosmart.health) and add it to your `.env` file.
>Unless you are developing the GoSmart Dictionary Service, you can use the default value.

Create a `.env` file in the project root if you want to customize local directories or GoSmart Dictionary Service settings:

```dotenv
GOSMART_DCK_HOST=127.0.0.1
GOSMART_DCK_PORT=8082
GOSMART_DCK_ALLOWED_INPUT_DIRS=["./test_fixtures"]
GOSMART_DCK_ALLOW_REMOTE_URIS=true
GOSMART_DCK_DICTIONARY_BASE_URL=https://ds.gosmart.health
# Optional outbound API key or Bearer token for GoSmart Dictionary Service
GOSMART_DCK_DICTIONARY_API_KEY=gs_dict_your_key_here
GOSMART_DCK_REDACT_PHI=true
GOSMART_DCK_LOG_FORMAT=console
```

### 3. Start the Local REST Service

Launch the FastAPI application locally with Uvicorn:

```bash
uv run uvicorn gosmart_dck.main:app --host 127.0.0.1 --port 8082 --reload
```

Verify the server is running and inspect the interactive OpenAPI schema:

- **Health Check:** `http://127.0.0.1:8082/health`
- **Swagger UI (OpenAPI):** `http://127.0.0.1:8082/docs`

```bash
curl http://127.0.0.1:8082/health
```

```json
{
  "status": "ok",
  "service": "gosmart-dck",
  "version": "0.1.1",
  "non_clinical_dev_tool": true
}
```

### 4. Validate DICOM Files via `/api/v1/validate`

`POST /api/v1/validate` accepts multipart file uploads, JSON URI lists, or both together in one request. Every submission returns a `run_id` and a `results` array containing per-item statuses, warnings, messages, and inline CSV report streams.

=== "Multipart File Upload"

    ```bash
    curl -X POST http://127.0.0.1:8082/api/v1/validate \
      -F "files=@./synthetic_01.dcm" \
      -F "files=@./synthetic_02.dcm"
    ```

=== "JSON URI List (Local & Remote)"

    Local filesystem paths and `file://` URIs must reside inside `GOSMART_DCK_ALLOWED_INPUT_DIRS`. Remote `http://` and `https://` URIs are enabled by default and can be restricted via `GOSMART_DCK_ALLOWED_REMOTE_HOSTS`.

    ```bash
    curl -X POST http://127.0.0.1:8082/api/v1/validate \
      -H "Content-Type: application/json" \
      -d '{
        "uris": [
          "file:///absolute/path/inside/allowed_dir/synthetic_01.dcm",
          "https://fixtures.internal/ct_slice_02.dcm"
        ]
      }'
    ```

=== "Combined Files + URIs"

    ```bash
    curl -X POST http://127.0.0.1:8082/api/v1/validate \
      -F "files=@./synthetic_01.dcm" \
      -F 'uris=["https://fixtures.internal/ct_slice_02.dcm"]'
    ```

=== "Retrieve or Purge a Run"

    ```bash
    # Fetch run status and inline CSV report streams
    curl http://127.0.0.1:8082/api/v1/validate/{run_id}

    # Immediately purge tracked datasets and CSV results from ephemeral memory
    curl -X DELETE http://127.0.0.1:8082/api/v1/validate/{run_id}
    ```

#### Example Response

```json
{
  "run_id": "2c8b0f6b7a904a1d9c569a3e2c7c8d10",
  "status": "COMPLETED",
  "message": "Processed 1 item(s): 1 succeeded, 0 failed.",
  "total_submitted": 1,
  "succeeded_count": 1,
  "failed_count": 0,
  "results": [
    {
      "resource_id": "7f91a2e411224c3d8f90123456789abc",
      "run_id": "2c8b0f6b7a904a1d9c569a3e2c7c8d10",
      "source_kind": "MULTIPART",
      "source_label": "synthetic_01.dcm",
      "status": "COMPLETED",
      "message": "Validation completed (Part-10=PASS, IOD fails=0, Element fails=0, Element warns=0, Frames=1 [GOOD=1, SUSPECT=0, BAD=0]).",
      "warnings": [],
      "byte_size": 14320,
      "has_preamble": true,
      "has_dicm_magic": true,
      "sop_class_uid": "1.2.840.10008.5.1.4.1.1.2",
      "sop_instance_uid": "1.2.826.0.1.3680043.8.498.1001",
      "series_instance_uid": "1.2.826.0.1.3680043.8.498.2001",
      "transfer_syntax_uid": "1.2.840.10008.1.2.1",
      "csv_streams": {
        "iod_csv": "run_id,instance_uid,series_uid,file_name,sop_class_uid,ciod_name,...\r\n...",
        "element_csv": "run_id,instance_uid,module_or_macro,attribute_path,tag,keyword,...\r\n...",
        "pixel_csv": "run_id,instance_uid,series_uid,modality,transfer_syntax_uid,...\r\n..."
      },
      "created_at": "2026-12-10T18:45:00Z",
      "expires_at": "2026-12-10T19:45:00Z"
    }
  ]
}
```

!!! tip "Kind-Gentle Handling of Headerless DICOM Files"
    If an uploaded DICOM file is missing the 128-byte Part-10 preamble or `"DICM"` prefix, `gosmart-dck` records a descriptive message in `warnings` and attempts best-effort parsing with `pydicom.dcmread(..., force=True)`. Valid headerless DICOM datasets continue through all 4 compliance stages and inline CSV generation, whereas non-DICOM binary files are isolated with `status: "FAILED"` without interrupting sibling items in the same batch.

### 5. Run Validations from the Command Line (CLI)

You can execute the full 4-stage compliance pipeline directly from your terminal using `gosmart-dck` (or `python -m gosmart_dck`) without starting the FastAPI server. An active GoSmart Dictionary Service (`GOSMART_DCK_DICTIONARY_BASE_URL` or `--dictionary-url`) is required; if unreachable, `gosmart-dck` fails fast without silent fallback. The CLI prints a zero-PHI Rich diagnosis summary plus compiler-style diagnostics to the console, saves a plain-text diagnostic log (`<output-folder>/gosmart_dck_diagnostics.log` or `--diagnostic-log`), and writes per-instance RFC 4180 CSV reports named `{sop_uid}.{status}.iod.csv`, `{sop_uid}.{status}.element.csv`, and `{sop_uid}.{status}.pixel.csv` (`status` in `ok`, `warn`, `error`):

```bash
# Minimum use case: single DICOM file, CSVs & diagnostic log written to current working directory
uv run gosmart-dck ./synthetic_01.dcm

# Scan a directory recursively (skips hidden .* files/dirs) and write CSVs + log into an output folder
uv run gosmart-dck -i ./dicom_folder -o ./csv_reports

# Long flags, custom diagnostic log path, and module invocation
uv run gosmart-dck --input-folder ./dicom_folder --output-folder ./csv_reports --diagnostic-log ./diag.log --verbose
uv run python -m gosmart_dck ./synthetic_01.dcm
```

Exit codes: `0` (all files `ok`/`warn` or empty folder), `1` (one or more `error` files or unreachable Dictionary Service), `2` (invalid arguments or missing input path).

---

## Key Configuration Reference

| Environment Variable | Default | Description |
| :--- | :--- | :--- |
| `GOSMART_DCK_HOST` | `127.0.0.1` | FastAPI bind host (loopback-only default). |
| `GOSMART_DCK_PORT` | `8082` | FastAPI HTTP listen port. |
| `GOSMART_DCK_ALLOWED_INPUT_DIRS` | `.` | Allowlisted local directory roots (comma-separated or JSON array) for local paths and `file://` URIs. |
| `GOSMART_DCK_ALLOW_REMOTE_URIS` | `true` | Enable or disable `http://` and `https://` remote DICOM URI downloads. |
| `GOSMART_DCK_ALLOWED_REMOTE_HOSTS` | *(empty)* | Optional comma-separated or JSON list of allowed remote hostnames (empty allows all hosts when remote URIs are enabled). |
| `GOSMART_DCK_URI_FETCH_TIMEOUT_SEC` | `30.0` | Timeout in seconds for downloading remote DICOM URIs. |
| `GOSMART_DCK_MAX_UPLOAD_MB` | `512` | Maximum per-item upload or remote download size in MiB. |
| `GOSMART_DCK_MAX_FILES_PER_REQUEST` | `64` | Maximum combined multipart files and URIs per `/api/v1/validate` request. |
| `GOSMART_DCK_STORAGE_TTL_SEC` | `3600` | Ephemeral `StorageManager` TTL in seconds before automatic expiration. |
| `GOSMART_DCK_STORAGE_MAX_ITEMS` | `512` | Maximum tracked resources retained in `StorageManager`. |
| `GOSMART_DCK_STORAGE_MAX_MEMORY_MB` | `1024` | Maximum aggregate in-memory dataset and CSV footprint in MiB. |
| `GOSMART_DCK_RELEASE_DATASET_AFTER_ANALYSIS` | `false` | Release in-memory `pydicom.Dataset` immediately after inline CSV generation while keeping CSV streams cached. |
| `GOSMART_DCK_DICTIONARY_BASE_URL` | `https://ds.gosmart.health` | Required active base URL for the GoSmart Dictionary Service REST API. |
| `GOSMART_DCK_DICTIONARY_API_KEY` | *(unset)* | Optional outbound API key (`gs_dict_*`) or Bearer token (masked as `SecretStr`). |
| `GOSMART_DCK_PATIENT_NAME_POLICY` | `standard` | `(0010,0010)` validation mode: `standard` (PS3.5 syntax only + `info[PN_EXTENDED_CHECK_SKIPPED]`) or `strict` (enforces `Family^Given`, Ideographic & Phonetic groups). |
| `GOSMART_DCK_REDACT_PHI` | `true` | Mask DICOM PS3.15 PHI values as `"[REDACTED]"` in `element_csv` output. |
| `GOSMART_DCK_LOG_FORMAT` | `json` | Structured log output format (`json` or `console`). |

---

## Verify Your Local Setup

Run the self-contained unit tests, linter, formatter check, and static type checker (no live external Dictionary Service is required for unit tests):

```bash
uv run ruff check .
uv run ruff format --check .
uv run pyrefly check
uv run pytest tests/unit/ --verbose
```

To preview this documentation site locally while making edits:

```bash
cd docs/zensical
uv run --group docs zensical serve
```
