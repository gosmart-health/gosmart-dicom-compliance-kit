# System Design Specification (SDS) / Software Architecture Description

**Document ID:** SDS-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Standard Alignment:** IEC 62304 Clause 5.3 / 5.4, FDA 21 CFR 820.30, ISO 13485:2016 Clause 7.3  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Executive Summary & Architectural Scope

This System Design Specification (SDS) describes the software architecture, subsystem decomposition, external service interfaces, and detailed unit design of the **GoSmart DICOM Compliance Kit (`gosmart-dck`)**, implementing the requirements defined in [`gsdck_000_software_requirements_spec.md`](./gsdck_000_software_requirements_spec.md) (`SRS-GSDCK-001`).

### 1.1 Intended Use, Deployment Boundary & Licensing

- **Development Tool Only (Not for Clinical Production Use):** `gosmart-dck` is strictly a software development, interoperability testing, and engineering quality-assurance verification tool built on **Python 3.14**, **FastAPI**, **Pydantic v2**, **Pykka**, **`structlog`**, **`pydicom`**, and **NumPy**. It is **not intended for clinical production use**, clinical diagnostic interpretation, or patient care workflows.
- **Non-Public Endpoint Posture:** The service is **not intended to be serviced on a public network endpoint** and binds to `127.0.0.1` by default (`REQ-SEC-001`). While the software emits prominent startup and OpenAPI disclaimers (`REQ-SEC-006`), the developer cannot technically prevent downstream operators from exposing the socket externally. Under the [Apache License, Version 2.0](../../LICENSE), `gosmart-dck` is distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**.
- **Reverse-Proxy Perimeter Delegation:** Inbound HTTP authentication, authorization, TLS termination, IP allowlisting, and rate limiting are **outside `gosmart-dck`'s scope** (`REQ-SEC-005`) and are expected to be provided externally via a reverse web proxy such as **LiteSpeed** or **Nginx** whenever deployed beyond localhost (see [`gsdck_060_authentication_authorization.md`](./gsdck_060_authentication_authorization.md)).
- **Ephemeral In-Memory Processing & Zero Direct Neo4j Coupling:** All inspected DICOM datasets, pixel buffers, inline CSV compliance report strings (`iod_csv`, `element_csv`, `pixel_csv`), and 7-day auto-rotating JSONL logs remain strictly local without exposing local filesystem paths to API clients (allowing future optional at-rest cache encryption). Normative DICOM standard knowledge graph data is consumed exclusively via the **GoSmart Dictionary Service REST API** (`REQ-INT-003`).

---

## 2. System Subsystem Architecture

### 2.1 Architectural Topology & Validation Sequence

```mermaid
flowchart LR
    subgraph HostCallers["Development / Internal Callers"]
        Graphite["GoSmart Graphite Host (In-Process SDK Import)"]
        LocalQA["Local Dev / QA Client"]
        RevProxy["External Reverse Proxy (LiteSpeed / Nginx — Out-of-Scope Auth/TLS)"]
    end

    subgraph GSDCK["gosmart-dck Process (Default Bind: 127.0.0.1:8082)"]
        Router["FastAPI APIRouter (/health, /api/v1/validate)"]
        Ingest["DicomIngestService + PathSandboxService"]
        Store["StorageManager (Thread-Safe In-Memory Datasets + Inline CSV Streams + TTL Eviction)"]
        SDK["ComplianceValidator SDK (gosmart_dck.service)"]

        subgraph Engine["Deterministic 4-Stage Pipeline (gosmart_dck.service)"]
            P10["1. Part10ValidatorService"]
            IOD["2. IodValidatorService + ConditionEvaluatorService"]
            ELM["3. ElementValidatorService"]
            PIX["4. PixelDecoderService + ImageQualityGateService"]
            P10 --> IOD --> ELM --> PIX
        end

        Cache["InMemoryDictionaryCache (Versioned LRU + TTL)"]
        HttpDict["HttpDictionaryClient (httpx)"]
        PhiRed["PhiRedactor + Inline CSV Formatter"]
        StructLog["structlog + 7-Day TimedRotatingFileHandler (gosmart_dck.core)"]

        Router --> Ingest
        Router --> Store
        Ingest --> Store
        Router --> SDK
        SDK --> Engine
        IOD --> Cache
        ELM --> Cache
        Cache --> HttpDict
        Engine --> PhiRed
        PhiRed --> Store
        Router -.-> StructLog
        SDK -.-> StructLog
    end

    subgraph Sources["DICOM Sources & Local Logs"]
        SourceDcm["Sandboxed Read-Only Local DICOM Files"]
        RemoteUri["Remote HTTP/HTTPS DICOM URIs"]
        LogDir["./logs/gosmart_dck.log (7-Day Rotation)"]
    end

    DictService["GoSmart Dictionary Service REST API"]

    Graphite --> SDK
    LocalQA -.->|"Loopback HTTP"| Router
    LocalQA --> RevProxy
    RevProxy -->|"Proxied to 127.0.0.1"| Router
    Ingest -->|"Read-Only ('rb')"| SourceDcm
    Ingest -->|"Streamed httpx GET"| RemoteUri
    StructLog --> LogDir
    HttpDict -->|"HTTP/HTTPS + Optional SecretStr Key"| DictService
```

```mermaid
sequenceDiagram
    participant Caller as REST Client / Graphite SDK
    participant API as POST /api/v1/validate
    participant Ingest as DicomIngestService & PathSandboxService
    participant Store as StorageManager
    participant Pipe as 4-Stage Pipeline & DictionaryCache

    Caller->>API: Multipart files[] and/or URIs (local file://, path, or http(s)://)
    API->>Ingest: Stream/fetch each item (bounded by MAX_UPLOAD_MB; best-effort continuation)
    Ingest->>Ingest: Pre-inspect 132-byte Part-10 header (warn if missing) + pydicom.dcmread(force=True)
    Ingest->>Store: Register TrackedValidationResource (parsed Dataset, status, warnings)
    API->>Pipe: Execute Stages 1–4 across ingested Datasets (continuing across non-fatal errors)
    Pipe->>Store: Apply PS3.15 PHI Redaction, store inline CsvReportStreams & release Dataset
    Store-->>API: ValidateRunResponse (run_id + results[] with status, message & CSV strings)
    API-->>Caller: HTTP 200 JSON (zero local file paths exposed)
```

### 2.2 Subpackage Decomposition (`src/gosmart_dck/`)

The repository follows the standard **GoSmart Graphite** six-subpackage layout:

| Subpackage | Module(s) | Mapped SRS Requirements |
| :--- | :--- | :--- |
| **`core`** | `config.py`, `logging.py`, `phi.py`, `exceptions.py`, `disclaimers.py` | `REQ-FUN-015`, `REQ-FUN-016`, `REQ-FUN-017`, `REQ-SEC-001`, `REQ-SEC-003`, `REQ-SEC-004`, `REQ-SEC-005`, `REQ-SEC-006` |
| **`model`** | `storage.py`, `validation.py`, `pixel.py`, `job.py`, `health.py` *(re-exports `models.dictionary` from peer `gosmart-models`)* | `REQ-FUN-001`–`REQ-FUN-014`, `REQ-FUN-017`, `REQ-INT-001`–`REQ-INT-003` |
| **`service`** | `dictionary_protocol.py`, `dictionary_service.py`, `ingest_service.py`, `storage_manager.py`, `path_sandbox_service.py`, `part10_service.py`, `condition_service.py`, `iod_service.py`, `element_service.py`, `pixel_gate_service.py`, `report_service.py`, `compliance_service.py`, `batch_job_service.py` | `REQ-FUN-001`–`REQ-FUN-014`, `REQ-INT-001`, `REQ-INT-003`, `REQ-PERF-001`–`REQ-PERF-004`, `REQ-SEC-002`, `REQ-SEC-003`, `REQ-SEC-005`, `REQ-SEC-007` |
| **`actor`** | Pykka background actors for asynchronous batch execution and `StorageManager` TTL cache sweeping | `REQ-FUN-013`, `REQ-FUN-014`, `REQ-PERF-003` |
| **`api`** | `dependencies.py`, `validate.py` — Mountable FastAPI `APIRouter` endpoints (`/health`, `/api/v1/validate`, `/api/v1/validate/{run_id}`) | `REQ-FUN-012`–`REQ-FUN-014`, `REQ-INT-002`, `REQ-SEC-002`, `REQ-SEC-006` |
| **`cli`** | `commands.py`, `formatter.py`, `__main__.py` — Typer + Rich terminal CLI (`gosmart-dck` / `python -m gosmart_dck`) with compiler-style console and diagnostic log file output | `REQ-INT-004`, `REQ-SEC-004`, `REQ-SEC-006`, `REQ-SEC-007` |
| **`main`** | `main.py` (`create_app()` standalone FastAPI application entrypoint) | `REQ-INT-002`, `REQ-SEC-001`, `REQ-SEC-006` |

### 2.3 Integration Surfaces & Execution Models

1. **In-Process Python SDK (`REQ-INT-001`):**
   - Exposes `ComplianceValidator(dictionary_client, settings)` (`gosmart_dck.service.compliance_service`) with `validate_file(...) -> FileValidationResult` and `validate_batch(...) -> BatchValidationResult`.
   - Designed for direct Python import inside **GoSmart Graphite** actors/services with zero FastAPI server overhead and zero global root-logger mutation (`REQ-FUN-015`). Propagates `DictionaryServiceError` immediately when the GoSmart Dictionary Service is unreachable (`REQ-INT-003`).
2. **Unified FastAPI REST Service (`REQ-INT-002`, `REQ-FUN-012`–`REQ-FUN-014`):**
   - `GET /health` — Returns service health, version, and non-clinical development disclaimer flag.
   - `POST /api/v1/validate` — Unified validation endpoint accepting **either or both** `multipart/form-data` DICOM file streams (`files`) and URI arrays (`uris`: sandboxed local paths, `file://` URIs, or remote `http(s)://` download URIs) or `application/json` (`{"uris": [...], "options": {...}}`). Operates in resilient best-effort mode for malformed DICOM items (continuing past per-item parse errors and missing Part-10 preambles), fails fast with HTTP `503 Service Unavailable` if the mandatory GoSmart Dictionary Service is unreachable (`REQ-INT-003`), and returns `ValidateRunResponse` containing `run_id` and `results: list[ValidationResourceResult]` with per-item `status`, `message`, `warnings`, and inline CSV report strings (`csv_streams`).
   - `GET /api/v1/validate/{run_id}` — Retrieves the tracked `ValidateRunResponse` (including per-item statuses and inline `iod_csv`, `element_csv`, and `pixel_csv` strings) from `StorageManager`.
   - `DELETE /api/v1/validate/{run_id}` — Explicitly purges all tracked in-memory `pydicom.Dataset` objects and inline CSV results for `run_id` from `StorageManager`.
3. **Terminal Command-Line Interface (`REQ-INT-004`):**
   - Exposes `gosmart-dck` (`[project.scripts]`) and `python -m gosmart_dck` powered by Typer and Rich (`gosmart_dck.cli.commands`, `gosmart_dck.cli.formatter`).
   - Supports single-file analysis (`gosmart-dck FILE`, writing CSVs and diagnostic logs to `CWD`) and directory scanning (`-i` / `--input-folder`, skipping hidden `.*` files/directories without DICOM pre-filtering), prints a zero-PHI Rich summary **and compiler-style diagnostic messages** (identifying severity/code, file/stage/module/tag/frame location, expected vs. actual state, and `help:` remediation advice), atomically writes per-instance `{sop_uid}.{status}.{iod,element,pixel}.csv` reports plus a persistent readable diagnostic log file (`gosmart_dck_diagnostics.log` / `{stem}.{status}.diagnostics.log`) to `-o` / `--output-folder` (or `CWD`), and exits immediately with code `1` and an explicit error banner if the GoSmart Dictionary Service is unavailable.

---

## 3. External Service Interfaces (GoSmart Dictionary Service REST APIs)

### 3.1 `DictionaryClient` Protocol & Domain DTOs (`REQ-INT-003`)

Core validation services depend strictly on the `typing.Protocol` interface `DictionaryClient` (`gosmart_dck.service.dictionary_protocol`) and shared immutable frozen Pydantic v2 DTOs (`models.dictionary` from peer `gosmart-models`, re-exported via `gosmart_dck.model`), isolating `gosmart-dck` from Neo4j drivers and HTTP transport details:

- `get_health() -> DictionaryServiceStatus` (`available: bool`, `dictionary_version: str`)
- `get_ciod_specification(sop_class_uid: str) -> CiodSpecification | None` (`sop_class_uid`, `ciod_id`, `ciod_name`, `is_retired`, `modules: tuple[ModuleUsageSpec, ...]`, `func_group_macros: tuple[FuncGroupMacroSpec, ...]`)
- `get_container_elements(container_id: str) -> tuple[ElementRequirementSpec, ...]` (`path`, `tag`, `requirement_type`, `structured_condition: ConditionExpr | None`, `conditional_statement: str | None`, `nested_macros: tuple[MacroIncludeSpec, ...]`, `standard_url: str | None`)
- `get_element_dictionary_entry(tag: str) -> ElementDictionaryEntry | None` (`tag`, `keyword`, `allowed_vrs: tuple[str, ...]`, `vm_spec: str`, `is_retired: bool`, `enumerated_values: tuple[str, ...]`, `defined_terms: tuple[str, ...]`, `cid: str | None`, `ps315_confidentiality_basic: bool`, `defining_modules: tuple[DefiningModuleRef, ...]`)
- `get_context_group(cid: str) -> ContextGroupSpecification | None` (`cid`, `name`, `is_extensible: bool`, `concepts: frozenset[tuple[str, str]]`)

### 3.2 Outbound HTTP Adapter, Fail-Fast Policy, Credentials & Caching (`REQ-INT-003`, `REQ-PERF-002`, `REQ-SEC-005`)

- **Mandatory Runtime Dependency (`REQ-INT-003`):** All runtime validation workflows require an active GoSmart Dictionary Service (online `https://ds.gosmart.health` or user-hosted local instance via `GOSMART_DCK_DICTIONARY_BASE_URL`). When `HttpDictionaryClient` raises `DictionaryServiceError` (connection failure, timeout, HTTP 5xx after retries, or `available=False`), `ComplianceValidator`, `IodValidatorService`, and `ElementValidatorService` propagate the exception immediately with zero silent fallback.
- **`HttpDictionaryClient` (`service/dictionary_service.py`):** Uses `httpx` configured with `GOSMART_DCK_DICTIONARY_BASE_URL` (default `https://ds.gosmart.health`), `GOSMART_DCK_DICTIONARY_TIMEOUT_SEC` (`10.0`s), and bounded exponential-backoff retries (max 2 retries on connection timeout or HTTP `502`/`503`/`504`).
- **Outbound Credential Hygiene:** Optional `GOSMART_DCK_DICTIONARY_API_KEY` (`pydantic.SecretStr`) injects `X-API-Key` (for `gs_dict_*` keys) or `Authorization: Bearer` headers without exposing raw secret strings in `repr()` or `structlog` records.
- **`InMemoryDictionaryCache` (`service/dictionary_service.py`):** Thread-safe `RLock`-guarded LRU (`maxsize=2048`) + monotonic TTL (`ttl_sec=3600`) wrapper keyed by `(dictionary_version, method_name, key)`.
- **`MockDictionaryClient` (`service/dictionary_service.py`):** Deterministic fixture-backed implementation used exclusively by offline unit tests in `tests/unit/`.

---

## 4. Detailed Software Unit Design

### 4.1 Core Configuration, PHI Masking & Structured Logging (`gosmart_dck.core`)

1. **`Settings` (`core/config.py`, `REQ-FUN-017`):** Frozen `pydantic-settings` `BaseSettings` (`env_prefix="GOSMART_DCK_"`) following the GoSmart Graphite `.env` / `tests/.env` resolution pattern, managing host/port (`127.0.0.1:8082`), `ALLOWED_INPUT_DIRS`, `MAX_UPLOAD_MB` (`512`), `MAX_FILES_PER_REQUEST` (`64`), `ALLOW_REMOTE_URIS` (`True`), `ALLOWED_REMOTE_HOSTS` (`()`), `URI_FETCH_TIMEOUT_SEC` (`30.0`), `STORAGE_TTL_SEC` (`3600`), `STORAGE_MAX_ITEMS` (`512`), `STORAGE_MAX_MEMORY_MB` (`1024`), `RELEASE_DATASET_AFTER_ANALYSIS` (`False`), `REDACT_PHI` (`True`), `PATIENT_NAME_POLICY` (`"standard"` default or `"strict"`), Dictionary client/cache parameters, and logging rotation parameters.
2. **`PhiRedactor` (`core/phi.py`, `REQ-SEC-003`):** Evaluates whether an element is marked under `DicomConfidentialityProfile` (PS3.15 Basic Profile from the Dictionary Service) or belongs to the built-in PS3.15 fallback tag/VR set (Patient/Study/Institution identifiers, `PN`, UIDs, clinical dates/text). Replaces `display_value` with `"[REDACTED]"` **only at report serialization time** after raw value validation finishes.
3. **Structured Logging (`core/logging.py`, `REQ-FUN-015`, `REQ-FUN-016`, `REQ-SEC-004`):**
   - Configures `structlog` + stdlib `ProcessorFormatter` with `merge_contextvars`, defensive zero-PHI field scrubbing, `add_logger_name`, `add_log_level`, UTC ISO-8601 `TimeStamper(fmt="iso", utc=True)`, and `JSONRenderer` (or `ConsoleRenderer` for console dev mode).
   - Attaches `TimedRotatingFileHandler(filename="./logs/gosmart_dck.log", when="D", interval=7, backupCount=8, encoding="utf-8")` when `LOG_TO_FILE=True`.
   - `get_logger(__name__)` is side-effect-free on module import so **GoSmart Graphite** host handlers remain untouched; `setup_logging()` runs only inside standalone `gosmart_dck.main` startup.

### 4.2 Stages 1–3: Part-10, IOD/Macro & Element Services (`gosmart_dck.service`)

1. **`Part10ValidatorService` (`service/part10_service.py`, `REQ-FUN-001`, `REQ-SEC-007`):** Opens local files strictly read-only (`"rb"`), inspects bytes `0..131` for the 128-byte preamble and `"DICM"` magic marker (emitting warnings rather than aborting when a headerless DICOM object is otherwise intact), parses Group `0002` in Explicit VR Little Endian, verifies Media Storage UID parity with dataset `(0008,0016)`/`(0008,0018)`, and validates Transfer Syntax framing via `pydicom` (allowing silent parser absorption of rare missing sequence delimiters `FFFE,E0DD`/`FFFE,E00D` while deferring logical sequence completeness to Stage 3).
2. **`ConditionEvaluatorService` & `IodValidatorService` (`service/condition_service.py`, `service/iod_service.py`, `REQ-FUN-002`–`004`):** Evaluates AST-like structured predicates (`TAG_EQUALS`, `TAG_IN`, `TAG_PRESENT`, `AND`, `OR`, `NOT`) supplied by the Dictionary Service (`MET` / `NOT_MET`). Whenever a conditional Module, Functional Group Macro, Attribute Macro, or `1C`/`2C` element carries only prose `conditional_statement` text, `ConditionEvaluatorService` emits `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) alongside actual attribute presence—while `IodValidatorService` flags `FAIL` if a prose-conditional container is already populated in the dataset (`present=True`) yet missing required Type `1`/`2` elements. Propagates `DictionaryServiceError` directly without fallback.
3. **`ElementValidatorService` (`service/element_service.py`, `REQ-FUN-005`–`007`):** Recursively walks root elements and `SQ` items, building colon-delimited canonical paths (`ggggEEEE:ggggEEEE`) plus item indices (`[0]`) for diagnostics. Enforces Type `1`/`1C`/`2`/`2C`/`3` presence/emptiness (including whitespace-only Type `1` / active Type `1C` rejection as `EMPTY_TYPE_1_VALUE`, `WARN` [`CONDITIONAL_TYPE_1C_EMPTY`] for zero-length prose Type `1C`, explicit zero-length `PASS` `finding_detail` notes for Type `2` / active Type `2C`, empty required sequences, and incomplete `SQ`/Code Sequence items), polymorphic VR resolution, lexical VR regex/parser checks (including Gregorian calendar date validation on `DA`/`DT` and zero-PHI `[REDACTED]` substitution in `finding_detail`), `PN` (`PatientName`) structural & policy checks (`standard` PS3.5 syntax + informational skip diagnostic `PN_EXTENDED_CHECK_SKIPPED` surfaced in console, log, and `element.csv` `finding_detail`, vs. `strict` full-name/ideographic/phonetic enforcement via `GOSMART_DCK_PATIENT_NAME_POLICY`, CLI `--patient-name-policy`, or `ValidationOptions.patient_name_policy`), VM range checks, byte-length & padding checks, `SpecificCharacterSet` decoding, Enumerated Values & Defined Terms (preferring structured `ElementDictionaryEntry` lists with conservative PS3.3 `ElementRequirementSpec.description` extraction and integer/hex normalization for numeric VRs), `CID` code sequence membership, Private Creator (`gggg,0010`–`00FF`) block ownership, and structured out-of-IOD classification (`UnmappedElementContext`) identifying inactive Conditional (`C`, `NOT_MET`) CIOD modules, defining modules (`ElementDictionaryEntry.defining_modules`), and attribute/module retirement status.

### 4.3 Stage 4: Pixel Decoder, `ImageQualityGateService` & Series Aggregator (`gosmart_dck.service`)

1. **`PixelDecoderService` (`service/pixel_gate_service.py`, `REQ-FUN-008`, `REQ-PERF-003`, `REQ-PERF-004`):** Validates uncompressed byte-length and hardware stride divisors before streaming frames one-by-one via `pydicom.pixels.iter_pixels` backed by permissive local native plugins (`pylibjpeg-openjpeg`, `python-gdcm`, `pillow`, `pylibjpeg-rle`) covering uncompressed, RLE Lossless, JPEG (Baseline 8-bit, Extended 12-bit, Lossless, Lossless SV1), JPEG-LS (Lossless & Near-Lossless), JPEG 2000 (Lossless & Lossy), and HTJ2K (Lossless, RPCL, Lossy) Transfer Syntaxes, catching decompression errors as `DefectCode.DECODE_FAILURE` and marking yielded `ndarray` buffers read-only before releasing them post-assessment.
2. **`ImageQualityGateService` (`service/pixel_gate_service.py`, `REQ-FUN-009`, `REQ-FUN-010`, `REQ-PERF-001`):** Vectorized `float32` NumPy engine executing in `< 1.0 ms` per $512 \times 512$ frame:
   - Polarity (`MONOCHROME1` vs. `MONOCHROME2`) & `BitsStored`/signed rail check -> `ALL_BLACK`, `ALL_WHITE`, `UNIFORM_GRAY`.
   - Lag-1 spatial autocorrelation ($r_1 < 0.15$) + MSB/8-bit Shannon entropy ($> 7.2$ bits) -> `WHITE_NOISE`.
   - Active-row normalized 1D `rfft`/`irfft` cross-power peak ratio ($> 1.35$, $|\text{lag}| \ge 2$) -> `HORIZONTAL_SYNC_ERROR` + `row_shift_px` remediation hint.
   - 3-channel (`SamplesPerPixel == 3`) checks -> `PLANAR_CONFIG_MISMATCH`, `RGB_DECODED_AS_YBR`, `YBR_RAW_AS_RGB`, and `RGB_BGR_SWAP_SUSPECT` (`GateStatus.SUSPECT`; all other defects map to `GateStatus.BAD`; defect-free frames map to `GateStatus.GOOD`).
3. **`SeriesBoundaryAggregatorService` (`service/pixel_gate_service.py`, `REQ-FUN-011`):** Sorts batch series results by `(SeriesInstanceUID, InstanceNumber, frame_index)` and downgrades isolated leading/trailing ($\le 2$ edge slices) `ALL_BLACK` frames in `CT`/`MR`/`PT` volumes with `GOOD` interior slices to `BOUNDARY_AIR_SLICE` `SUSPECT` warnings while preserving `ALL_BLACK` context in `defect_codes` and `series_context_note`.

### 4.4 Unified Ingest, Ephemeral `StorageManager`, Path Sandboxing & Inline CSV Reporting (`service`, `api`)

- **`DicomIngestService` (`service/ingest_service.py`, `REQ-FUN-013`, `REQ-PERF-004`):** Streams `multipart/form-data` uploads, sandboxed local `file://` / filesystem paths, and remote `http(s)://` downloads (`httpx`) in bounded 64 KiB chunks enforcing `GOSMART_DCK_MAX_UPLOAD_MB`. Pre-inspects the 132-byte Part-10 header (recording gentle preamble warnings if missing), parses into in-memory `pydicom.Dataset` objects via `pydicom.dcmread(..., force=True)`, strips URL credentials/query secrets and local directory prefixes from `source_label`, and continues across individual item failures without stopping sibling items.
- **`StorageManager` (`service/storage_manager.py`, `REQ-FUN-012`, `REQ-FUN-014`):** Thread-safe `RLock`-guarded registry storing immutable `TrackedValidationResource` snapshots (retaining only the parsed `pydicom.Dataset` pointer, status, warnings, non-PHI UIDs, and inline `CsvReportStreams`). Enforces `STORAGE_TTL_SEC`, `STORAGE_MAX_ITEMS`, and `STORAGE_MAX_MEMORY_MB` eviction while protecting actively analyzing entries, supports `release_dataset(resource_id)` post-analysis, and serves as the single control plane for future optional encrypted local cache purging.
- **`PathSandboxService` (`service/path_sandbox_service.py`, `REQ-SEC-002`, `REQ-SEC-007`):** Resolves local paths and `file://` URIs via `Path.resolve(strict=True)`, rejecting non-local `file://` authorities, unsupported schemes (`s3://`, `gs://`), `..` traversal, and symlinks escaping `GOSMART_DCK_ALLOWED_INPUT_DIRS`.
- **Inline CSV Report Streams (`model/storage.py` & `service/report_service.py`, `REQ-FUN-012`):** REST responses deliver `iod_csv`, `element_csv`, and `pixel_csv` as inline UTF-8 RFC 4180 strings inside each `ValidationResourceResult` item in `ValidateRunResponse.results`, preventing direct client access to local DICOM or report files.

### 4.5 Compiler-Style Diagnostic Rendering & Test Failure Corpus Architecture (`cli`, `tests`)

1. **Compiler-Style Diagnostic Formatter (`cli/diagnostics.py` / `cli/formatter.py`, `REQ-INT-004`):**
   - Translates Part-10, IOD, Element/Sequence, Pixel Gate findings, and policy skip notices (`PN_EXTENDED_CHECK_SKIPPED`) into structured, zero-PHI compiler-style diagnostic blocks (`error[CODE]`, `warning[CODE]`, `info[CODE]`) featuring file location, pipeline stage, module/path/frame context, expected vs. actual state (keeping PHI values `[REDACTED]`), an optional zero-PHI `reason:` line (identifying active CIOD, defining or inactive conditional module names, and attribute/module retirement status for `STANDARD_ELEMENT_NOT_IN_IOD`), and a cause-specific `= help:` fix recommendation.
   - Emits formatted diagnostics to the CLI console and atomically persists a plain-text diagnostic log file in the CLI output directory (`-o` / `CWD`) for offline inspection.
2. **Controlled DICOM Failure Corpus Generator & Harness (`tests/`, `REQ-FUN-018`):**
   - Reads `tests/assets/sample-mr/` (`IM_0001.dcm`–`IM_0003.dcm`) strictly read-only and synthesizes deterministic Core and Extended failure fixtures (Part-10, Module/IOD, Type `1`/`1C`/`2`/`2C`, VR/VM/`PN`, logical Sequence, and Pixel/Series defects) with fresh deterministic `SOPInstanceUID`s.
   - Writes self-describing `.dcm` files and `manifest.json` into a persistent, gitignored local ephemeral output directory (`./tmp/dicom-failure-fixtures/` by default) without automatic deletion so developers can inspect generated files with `dcmdump` and feed them manually into `gosmart-dck`.

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
