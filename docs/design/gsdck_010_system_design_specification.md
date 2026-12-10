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
- **Local Data Residency & Zero Direct Neo4j Coupling:** All inspected DICOM files, pixel buffers, CSV reports, and 7-day auto-rotating JSONL logs remain strictly local. Normative DICOM standard knowledge graph data is consumed exclusively via the **GoSmart Dictionary Service REST API** (`REQ-INT-003`).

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
        Router["FastAPI APIRouter (gosmart_dck.api)"]
        SDK["ComplianceValidator SDK (gosmart_dck.service)"]
        JobMgr["BatchJobService & Pykka Actors (gosmart_dck.service / actor)"]

        subgraph Engine["Deterministic 4-Stage Pipeline (gosmart_dck.service)"]
            P10["1. Part10ValidatorService"]
            IOD["2. IodValidatorService + ConditionEvaluatorService"]
            ELM["3. ElementValidatorService"]
            PIX["4. PixelDecoderService + ImageQualityGateService"]
            P10 --> IOD --> ELM --> PIX
        end

        Cache["InMemoryDictionaryCache (Versioned LRU + TTL)"]
        HttpDict["HttpDictionaryClient (httpx)"]
        CsvRep["CsvReportWriterService + PhiRedactor + TtlReportStoreService"]
        StructLog["structlog + 7-Day TimedRotatingFileHandler (gosmart_dck.core)"]

        Router --> SDK
        Router --> JobMgr
        JobMgr --> SDK
        SDK --> Engine
        IOD --> Cache
        ELM --> Cache
        Cache --> HttpDict
        Engine --> CsvRep
        Router -.-> StructLog
        SDK -.-> StructLog
    end

    subgraph Storage["Local Disk Storage"]
        SourceDcm["Read-Only Source DICOM Files"]
        ReportDir["./reports/{run_id}/*.csv (TTL Purged)"]
        LogDir["./logs/gosmart_dck.log (7-Day Rotation)"]
    end

    DictService["GoSmart Dictionary Service REST API"]

    Graphite --> SDK
    LocalQA -.->|"Loopback HTTP"| Router
    LocalQA --> RevProxy
    RevProxy -->|"Proxied to 127.0.0.1"| Router
    SDK --> SourceDcm
    CsvRep --> ReportDir
    Router --> ReportDir
    StructLog --> LogDir
    HttpDict -->|"HTTP/HTTPS + Optional SecretStr Key"| DictService
```

```mermaid
sequenceDiagram
    participant Caller as Graphite SDK / FastAPI Endpoint
    participant Val as ComplianceValidator
    participant Pipe as 4-Stage Pipeline
    participant Cache as DictionaryCache / DictionaryClient
    participant Store as CsvReportWriterService & TtlReportStoreService

    Caller->>Val: validate_file(source, options)
    Val->>Pipe: Stage 1 — Inspect Part-10 Preamble, Group 0002 & Framing
    Val->>Cache: Resolve SOPClassUID -> CiodSpecification (LRU/TTL hit or REST GET)
    Cache-->>Val: CiodSpecification + Modules + Macros + Elements + PS3.15 Flags
    Val->>Pipe: Stage 2 — Evaluate Modules/Macros & Structured vs Prose Conditions
    Val->>Pipe: Stage 3 — Traverse Dataset/SQs, Validate Types, VR, VM, Length, CIDs, Private Creators
    Val->>Pipe: Stage 4 — Decode Transfer Syntax & Run NumPy ImageQualityGate (<1 ms/frame)
    Val->>Store: Apply PS3.15 PHI Redaction & Atomically Write iod / elements / pixels CSVs
    Store-->>Val: ReportArtifactPaths + ValidationRunSummary
    Val-->>Caller: FileValidationResult (Pydantic v2) / HTTP 200 JSON + Report URLs
```

### 2.2 Subpackage Decomposition (`src/gosmart_dck/`)

The repository follows the standard **GoSmart Graphite** six-subpackage layout:

| Subpackage | Module(s) | Mapped SRS Requirements |
| :--- | :--- | :--- |
| **`core`** | `config.py`, `logging.py`, `phi.py`, `exceptions.py`, `disclaimers.py` | `REQ-FUN-015`, `REQ-FUN-016`, `REQ-FUN-017`, `REQ-SEC-001`, `REQ-SEC-003`, `REQ-SEC-004`, `REQ-SEC-005`, `REQ-SEC-006` |
| **`model`** | `validation.py`, `pixel.py`, `job.py`, `health.py` *(re-exports `models.dictionary` from peer `gosmart-models`)* | `REQ-FUN-001`–`REQ-FUN-013`, `REQ-FUN-017`, `REQ-INT-001`–`REQ-INT-003` |
| **`service`** | `dictionary_protocol.py`, `dictionary_service.py`, `part10_service.py`, `condition_service.py`, `iod_service.py`, `element_service.py`, `pixel_gate_service.py`, `report_service.py`, `path_sandbox_service.py`, `compliance_service.py` (re-exported at `gosmart_dck`), `batch_job_service.py` | `REQ-FUN-001`–`REQ-FUN-014`, `REQ-INT-001`, `REQ-INT-003`, `REQ-PERF-001`–`REQ-PERF-004`, `REQ-SEC-002`, `REQ-SEC-003`, `REQ-SEC-005`, `REQ-SEC-007` |
| **`actor`** | Pykka background actors for asynchronous batch execution and TTL report sweeping | `REQ-FUN-013`, `REQ-FUN-014`, `REQ-PERF-003` |
| **`api`** | Mountable FastAPI `APIRouter` endpoints (`/health`, `/api/v1/validations/*`, `/api/v1/reports/*`) | `REQ-FUN-013`, `REQ-INT-002`, `REQ-SEC-002`, `REQ-SEC-006` |
| **`cli`** | Typer + Rich command-line entrypoints for local development utilities | Operational / Dev UX |
| **`main`** | `main.py` (standalone FastAPI application entrypoint) | `REQ-INT-002`, `REQ-SEC-001`, `REQ-SEC-006` |

### 2.3 Dual Integration Surfaces & Execution Models

1. **In-Process Python SDK (`REQ-INT-001`):**
   - Exposes `ComplianceValidator(dictionary_client, settings)` (`gosmart_dck.service.compliance_service`, re-exported at `gosmart_dck`) with `validate_file(...) -> FileValidationResult` and `validate_batch(...) -> BatchValidationResult`.
   - Designed for direct Python import inside **GoSmart Graphite** actors/services with zero FastAPI server overhead and zero global root-logger mutation (`REQ-FUN-015`).
2. **FastAPI REST Service (`REQ-INT-002`, `REQ-FUN-013`):**
   - `GET /health` — Returns service health, version, non-clinical development disclaimer flag, and Dictionary Service status.
   - `POST /api/v1/validations/file` — Synchronous validation of a `multipart/form-data` upload (bounded by `GOSMART_DCK_MAX_UPLOAD_MB`) or sandboxed local `file_path`.
   - `POST /api/v1/validations/batch` — Asynchronous validation of a sandboxed local `directory_path` or file list, returning `202 Accepted` with `job_id`.
   - `GET /api/v1/validations/jobs/{job_id}` — Polls job state (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`), instance progress, series summary, and report URLs (`< 100 ms` p95).
   - `GET /api/v1/reports/{run_id}/{report_type}` & `DELETE /api/v1/reports/{run_id}` — Streams `iod`, `elements`, or `pixels` CSV reports or purges report artifacts on demand.

---

## 3. External Service Interfaces (GoSmart Dictionary Service REST APIs)

### 3.1 `DictionaryClient` Protocol & Domain DTOs (`REQ-INT-003`)

Core validation services depend strictly on the `typing.Protocol` interface `DictionaryClient` (`gosmart_dck.service.dictionary_protocol`) and shared immutable frozen Pydantic v2 DTOs (`models.dictionary` from peer `gosmart-models`, re-exported via `gosmart_dck.model`), isolating `gosmart-dck` from Neo4j drivers and HTTP transport details:

- `get_health() -> DictionaryServiceStatus` (`available: bool`, `dictionary_version: str`)
- `get_ciod_specification(sop_class_uid: str) -> CiodSpecification | None` (`sop_class_uid`, `ciod_id`, `ciod_name`, `is_retired`, `modules: tuple[ModuleUsageSpec, ...]`, `func_group_macros: tuple[FuncGroupMacroSpec, ...]`)
- `get_container_elements(container_id: str) -> tuple[ElementRequirementSpec, ...]` (`path`, `tag`, `requirement_type`, `structured_condition: ConditionExpr | None`, `conditional_statement: str | None`, `nested_macros: tuple[MacroIncludeSpec, ...]`, `standard_url: str | None`)
- `get_element_dictionary_entry(tag: str) -> ElementDictionaryEntry | None` (`tag`, `keyword`, `allowed_vrs: tuple[str, ...]`, `vm_spec: str`, `is_retired: bool`, `enumerated_values: tuple[str, ...]`, `defined_terms: tuple[str, ...]`, `cid: str | None`, `ps315_confidentiality_basic: bool`)
- `get_context_group(cid: str) -> ContextGroupSpecification | None` (`cid`, `name`, `is_extensible: bool`, `concepts: frozenset[tuple[str, str]]`)

### 3.2 Outbound HTTP Adapter, Credentials & Caching (`REQ-PERF-002`, `REQ-SEC-005`)

- **`HttpDictionaryClient` (`service/dictionary_service.py`):** Uses `httpx` configured with `GOSMART_DCK_DICTIONARY_BASE_URL` (default `http://127.0.0.1:8081`), `GOSMART_DCK_DICTIONARY_TIMEOUT_SEC` (`10.0`s), and bounded exponential-backoff retries (max 2 retries on connection timeout or HTTP `502`/`503`/`504`).
- **Outbound Credential Hygiene:** Optional `GOSMART_DCK_DICTIONARY_API_KEY` (`pydantic.SecretStr`) injects `X-API-Key` (for `gs_dict_*` keys) or `Authorization: Bearer` headers without exposing raw secret strings in `repr()` or `structlog` records.
- **`InMemoryDictionaryCache` (`service/dictionary_service.py`):** Thread-safe `RLock`-guarded LRU (`maxsize=2048`) + monotonic TTL (`ttl_sec=3600`) wrapper keyed by `(dictionary_version, method_name, key)`.
- **`MockDictionaryClient` (`service/dictionary_service.py`):** Deterministic fixture-backed implementation used by `tests/unit/` so unit suites run 100% offline.

---

## 4. Detailed Software Unit Design

### 4.1 Core Configuration, PHI Masking & Structured Logging (`gosmart_dck.core`)

1. **`Settings` (`core/config.py`, `REQ-FUN-017`):** Frozen `pydantic-settings` `BaseSettings` (`env_prefix="GOSMART_DCK_"`) following the GoSmart Graphite `.env` / `tests/.env` resolution pattern, managing host/port (`127.0.0.1:8082`), `ALLOWED_INPUT_DIRS`, `MAX_UPLOAD_MB` (`512`), `REPORT_DIR` (`./reports`), `REPORT_TTL_SEC` (`86400`), `REDACT_PHI` (`True`), Dictionary client/cache parameters, and logging rotation parameters.
2. **`PhiRedactor` (`core/phi.py`, `REQ-SEC-003`):** Evaluates whether an element is marked under `DicomConfidentialityProfile` (PS3.15 Basic Profile from the Dictionary Service) or belongs to the built-in PS3.15 fallback tag/VR set (Patient/Study/Institution identifiers, `PN`, UIDs, clinical dates/text). Replaces `display_value` with `"[REDACTED]"` **only at report serialization time** after raw value validation finishes.
3. **Structured Logging (`core/logging.py`, `REQ-FUN-015`, `REQ-FUN-016`, `REQ-SEC-004`):**
   - Configures `structlog` + stdlib `ProcessorFormatter` with `merge_contextvars`, defensive zero-PHI field scrubbing, `add_logger_name`, `add_log_level`, UTC ISO-8601 `TimeStamper(fmt="iso", utc=True)`, and `JSONRenderer` (or `ConsoleRenderer` for console dev mode).
   - Attaches `TimedRotatingFileHandler(filename="./logs/gosmart_dck.log", when="D", interval=7, backupCount=8, encoding="utf-8")` when `LOG_TO_FILE=True`.
   - `get_logger(__name__)` is side-effect-free on module import so **GoSmart Graphite** host handlers remain untouched; `setup_logging()` runs only inside standalone `gosmart_dck.main` startup.

### 4.2 Stages 1–3: Part-10, IOD/Macro & Element Services (`gosmart_dck.service`)

1. **`Part10ValidatorService` (`service/part10_service.py`, `REQ-FUN-001`, `REQ-SEC-007`):** Opens files strictly read-only (`"rb"`), inspects bytes `0..131` for the 128-byte preamble and `"DICM"` magic marker, parses Group `0002` in Explicit VR Little Endian, verifies Media Storage UID parity with dataset `(0008,0016)`/`(0008,0018)`, and validates Transfer Syntax framing and sequence delimiters via `pydicom` (`defer_size` / controlled read with strict warning/exception capture).
2. **`ConditionEvaluatorService` & `IodValidatorService` (`service/condition_service.py`, `service/iod_service.py`, `REQ-FUN-002`–`004`):** Evaluates AST-like structured predicates (`TAG_EQUALS`, `TAG_IN`, `TAG_PRESENT`, `AND`, `OR`, `NOT`) when supplied by the Dictionary Service (`MET` / `NOT_MET`). Whenever a conditional Module, Functional Group Macro, Attribute Macro, or `1C`/`2C` element carries only prose `conditional_statement` text, `ConditionEvaluatorService` emits `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) alongside actual attribute presence.
3. **`ElementValidatorService` (`service/element_service.py`, `REQ-FUN-005`–`007`):** Recursively walks root elements and `SQ` items, building colon-delimited canonical paths (`ggggEEEE:ggggEEEE`) plus item indices (`[0]`) for diagnostics. Enforces Type `1`/`1C`/`2`/`2C`/`3` presence/emptiness, polymorphic VR resolution, lexical VR regex/parser checks, VM range checks, byte-length & padding checks, `SpecificCharacterSet` decoding, Enumerated/Defined Terms, `CID` code sequence membership, and Private Creator (`gggg,0010`–`00FF`) block ownership.

### 4.3 Stage 4: Pixel Decoder, `ImageQualityGateService` & Series Aggregator (`gosmart_dck.service`)

1. **`PixelDecoderService` (`service/pixel_gate_service.py`, `REQ-FUN-008`, `REQ-PERF-003`, `REQ-PERF-004`):** Validates uncompressed byte-length and hardware stride divisors before decoding frames iteratively (or per-frame generator where supported) via `pydicom` + local native plugins, catching decompression errors as `DefectCode.DECODE_FAILURE` and releasing frame `ndarray` buffers immediately after assessment.
2. **`ImageQualityGateService` (`service/pixel_gate_service.py`, `REQ-FUN-009`, `REQ-FUN-010`, `REQ-PERF-001`):** Vectorized `float32` NumPy engine executing in `< 1.0 ms` per $512 \times 512$ frame:
   - Polarity (`MONOCHROME1` vs. `MONOCHROME2`) & `BitsStored`/signed rail check -> `ALL_BLACK`, `ALL_WHITE`, `UNIFORM_GRAY`.
   - Lag-1 spatial autocorrelation ($r_1 < 0.15$) + MSB/8-bit Shannon entropy ($> 7.2$ bits) -> `WHITE_NOISE`.
   - Active-row normalized 1D `rfft`/`irfft` cross-power peak ratio ($> 1.35$, $|\text{lag}| \ge 2$) -> `HORIZONTAL_SYNC_ERROR` + `row_shift_px` remediation hint.
   - 3-channel (`SamplesPerPixel == 3`) checks -> `PLANAR_CONFIG_MISMATCH`, `RGB_DECODED_AS_YBR`, `YBR_RAW_AS_RGB`, and `RGB_BGR_SWAP_SUSPECT` (`GateStatus.SUSPECT`; all other defects map to `GateStatus.BAD`; defect-free frames map to `GateStatus.GOOD`).
3. **`SeriesBoundaryAggregatorService` (`service/pixel_gate_service.py`, `REQ-FUN-011`):** Sorts batch series results by `(SeriesInstanceUID, InstanceNumber, frame_index)` and downgrades isolated leading/trailing ($\le 2$ edge slices) `ALL_BLACK` frames in `CT`/`MR`/`PT` volumes with `GOOD` interior slices to `BOUNDARY_AIR_SLICE` warnings.

### 4.4 Reporting, Path Sandboxing, Batch Jobs & FastAPI Layer (`service`, `actor`, `api`)

- **`CsvReportWriterService` & `TtlReportStoreService` (`service/report_service.py`, `REQ-FUN-012`, `REQ-FUN-014`):** Writes `iod_compliance.csv`, `element_compliance.csv`, and `pixel_compliance.csv` to temporary files inside `GOSMART_DCK_REPORT_DIR/{run_id}/` and atomically renames them on completion; a periodic background task/actor purges directories older than `REPORT_TTL_SEC`.
- **`PathSandboxService` (`service/path_sandbox_service.py`, `REQ-SEC-002`):** Resolves `Path(raw_path).resolve(strict=True)` after rejecting URL schemes and symlinks escaping `GOSMART_DCK_ALLOWED_INPUT_DIRS`, and enforces `GOSMART_DCK_MAX_UPLOAD_MB`.
- **`BatchJobService` (`service/batch_job_service.py`) & Pykka Actors (`actor/`, `REQ-FUN-013`, `REQ-PERF-003`):** Executes multi-file validations asynchronously without blocking FastAPI's event loop, publishing immutable `BatchJobState` snapshots for polling endpoints.

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
