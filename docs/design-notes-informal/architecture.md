# System Architecture Outline (`gosmart-dck`)

**Project:** GoSmart DICOM Compliance Kit (`gosmart-dicom-compliance-kit` / `gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Status:** Architecture Baseline (Aligned with `SRS-GSDCK-001`)  
**Target Downstream Specifications:** [`gsdck_000_software_requirements_spec.md`](../design/gsdck_000_software_requirements_spec.md), [`gsdck_010_system_design_specification.md`](../design/gsdck_010_system_design_specification.md)

---

## 1. Executive Summary & System Scope

**GoSmart DICOM Compliance Kit (`gosmart-dck`)** is a local-first Python 3.14 **development toolkit and engineering QA verification service** for deterministic DICOM PS3.10 file structure verification, SOP Class Information Object Definition (IOD) & Macro conformance validation, Data Element conformance validation, and sub-millisecond pixel/frame integrity gating.

### 1.1 Architectural Constraints, Intended Use & Licensing Posture

- **Development Tool Only (Not for Clinical Production Use):** `gosmart-dck` is strictly a software development, interoperability testing, and QA verification tool. It is **not intended for clinical production use**, clinical diagnostic viewing, or patient care decision-making (structured under **IEC 62304 Class A** engineering discipline).
- **Non-Public Endpoint Posture (Operator Responsibility):** `gosmart-dck` is **not intended to be serviced on a public network endpoint**. While the application binds to `127.0.0.1` by default and emits prominent warnings, the software developer **cannot technically enforce or prevent** a downstream operator from rebinding or exposing it externally. Under the [Apache License, Version 2.0](../../LICENSE), the software is distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, and operators assume sole responsibility for deployment isolation.
- **External Reverse Proxy Security Boundary (Out of Scope):** Inbound REST API authentication, authorization, TLS termination, IP allowlisting, and rate limiting are **explicitly outside `gosmart-dck`'s scope** and are expected to be provided externally via a reverse web proxy such as **LiteSpeed** or **Nginx** whenever deployed beyond localhost.
- **Local-Only Data Boundary & PHI Safeguards:** All DICOM input streams, local files, decoded pixel buffers, generated CSV compliance reports, and rotating application logs reside strictly on the local disk or in local process memory. Zero DICOM payloads or pixel frames are transmitted to external cloud services. Prominent Protected Health Information (PHI) warnings are emitted in startup banners and OpenAPI metadata, PHI is scrubbed from structured logs, and configurable PS3.15 attribute value redaction is applied to generated CSV reports.
- **Graphite Ecosystem Integration:** Designed primarily as an importable Python package/SDK (`gosmart_dck`) that integrates directly in-process within the **GoSmart Graphite** ecosystem, wrapped by a thin, mountable FastAPI HTTP layer (`APIRouter` + standalone Uvicorn app). No CLI surface is required in v1.
- **Externalized DICOM Knowledge Graph:** Normative DICOM standard definitions (SOP Classes, CIODs, Modules, Functional Group & Attribute Macros, Data Elements, Context Groups, and PS3.15 Confidentiality Profiles) are retrieved exclusively via the **GoSmart Dictionary Service REST API** behind a mockable `DictionaryClient` protocol. `gosmart-dck` maintains **no direct Neo4j driver or database connection**.

---

## 2. System Context & Component Architecture

```mermaid
flowchart LR
    subgraph Callers["Host & Client Callers (Private / Development Network Only)"]
        Graphite["GoSmart Graphite Host (In-Process Python Import)"]
        DevClient["Local Dev / QA HTTP Client"]
        Proxy["Optional Reverse Web Proxy (LiteSpeed / Nginx — TLS & AuthN/AuthZ)"]
    end

    subgraph DCK["gosmart-dck (Local Process Boundary — Default 127.0.0.1)"]
        API["FastAPI Layer (APIRouter / Uvicorn — No Built-in Inbound Auth)"]
        SDK["Core Python SDK (ComplianceValidator)"]
        Jobs["Async Batch Job Manager (In-Memory / Local State)"]

        subgraph Pipeline["4-Stage Deterministic Validation Pipeline"]
            S1["Stage 1: Part-10 File Structure Validator"]
            S2["Stage 2: IOD & Macro Conformance Engine"]
            S3["Stage 3: Data Element Conformance Engine"]
            S4["Stage 4: Pixel Decoder & ImageQualityGate (NumPy)"]
            S1 --> S2 --> S3 --> S4
        end

        DictCache["Versioned In-Memory LRU + TTL Cache"]
        DictClient["DictionaryClient Protocol (httpx Adapter)"]
        Reporter["Report Generator & PHI Redactor"]
        Logger["Structured Logger (structlog + 7-Day Rotating JSONL)"]

        API --> SDK
        API --> Jobs
        Jobs --> SDK
        SDK --> Pipeline
        S2 --> DictCache
        S3 --> DictCache
        DictCache --> DictClient
        Pipeline --> Reporter
        API -.-> Logger
        SDK -.-> Logger
    end

    subgraph LocalFS["Local Filesystem Storage"]
        DicomIn["Local DICOM Files / Series Directories"]
        CsvOut["TTL-Managed CSV Reports (iod / elements / pixels)"]
        LogFiles["./logs/gosmart_dck.log (7-Day Auto-Rotation)"]
    end

    subgraph External["GoSmart Ecosystem Service"]
        DictSvc["GoSmart Dictionary Service (REST API)"]
    end

    Graphite --> SDK
    DevClient --> Proxy
    Proxy --> API
    DevClient -.->|"Loopback (127.0.0.1)"| API
    SDK --> DicomIn
    Reporter --> CsvOut
    API --> CsvOut
    Logger --> LogFiles
    DictClient -->|"HTTPS / HTTP + Optional Outbound API Key"| DictSvc
```

### 2.1 Planned Package Decomposition (`src/gosmart_dck/`)

The repository mirrors the peer **GoSmart Graphite** six-subpackage architecture:

| Subpackage | Module(s) | Responsibility |
| :--- | :--- | :--- |
| `gosmart_dck.core` | `config.py`, `logging.py`, `phi.py`, `exceptions.py`, `disclaimers.py` | Frozen `pydantic-settings` `Settings` (`GOSMART_DCK_` prefix), GoSmart-standard `structlog` + 7-day `TimedRotatingFileHandler` JSONL logging with zero-PHI scrubbing, PS3.15 `PhiRedactor`, domain exceptions, and operational disclaimers. |
| `gosmart_dck.model` | `validation.py`, `pixel.py`, `job.py`, `health.py` *(re-exports `models.dictionary` from peer `gosmart-models`)* | Cross-thread immutable Pydantic v2 domain DTOs (`ConfigDict(frozen=True)`, read-only NumPy pixel buffers) for 4-stage compliance outputs, batch job snapshots, and health responses. Shared Dictionary Service REST contract DTOs reside in `gosmart-models` (`https://github.com/gosmart-health/gosmart-models`, `main`, `subdirectory="python"`, module `models.dictionary`). |
| `gosmart_dck.service` | `dictionary_protocol.py`, `dictionary_service.py`, `part10_service.py`, `condition_service.py`, `iod_service.py`, `element_service.py`, `pixel_gate_service.py`, `report_service.py`, `path_sandbox_service.py`, `compliance_service.py`, `batch_job_service.py` | `DictionaryClient` `Protocol` + HTTP/Cache/Mock adapters, 4-stage deterministic validators, `ImageQualityGateService` & series aggregator, atomic CSV writers & TTL report store, path sandboxing, `ComplianceValidator` SDK facade, and batch job coordinator. |
| `gosmart_dck.actor` | Pykka background actors | Asynchronous batch validation workers and periodic TTL report sweeper actors. |
| `gosmart_dck.api` | FastAPI `APIRouter` & endpoint modules | REST endpoints (`/health`, `/api/v1/validations/*`, `/api/v1/reports/*`); inbound AuthN/AuthZ/TLS delegated externally to LiteSpeed or Nginx reverse proxy. |
| `gosmart_dck.cli` | Typer + Rich CLI modules | Local developer/QA command-line utilities. |
| `gosmart_dck.main` | `main.py` | Standalone FastAPI application entrypoint (`setup_logging()`, non-clinical/non-public/PHI startup warning banner, router registration, TTL cleanup lifespan task). |

---

## 3. Integration Surfaces & Usage Flows

### 3.1 Importable Python SDK (Graphite Ecosystem Integration)

Graphite modules import `gosmart_dck` directly without spinning up an HTTP server:

- **Primary Entrypoints:**
  - `ComplianceValidator.validate_file(source: Path | bytes | BinaryIO, options: ValidationOptions | None = None) -> FileValidationResult`
  - `ComplianceValidator.validate_batch(sources: Path | Sequence[Path], options: ValidationOptions | None = None) -> BatchValidationResult`
- **SDK Output Contract:**
  - Returns strongly-typed Pydantic v2 models (`FileValidationResult`, `BatchValidationResult`, `IodAssessment`, `ElementAssessment`, `FrameAssessment`, `QualityGateSummary`) alongside `ReportArtifactPaths` (`iod_csv_path`, `element_csv_path`, `pixel_csv_path`).
  - Does **not** mutate global stdlib logging handlers on import (see Section 7).

### 3.2 FastAPI REST Service Contract

All file paths supplied over HTTP must resolve within configured local allowed directories (`GOSMART_DCK_ALLOWED_INPUT_DIRS`); remote URLs (`http://`, `s3://`, etc.) and path-traversal sequences (`..`, unauthorized symlinks) are rejected. Inbound TLS and client authentication/authorization are delegated to an upstream **LiteSpeed** or **Nginx** reverse proxy when accessed over an internal network.

| Method & Path | Execution Mode | Purpose & Payload Summary |
| :--- | :--- | :--- |
| `GET /health` | Sync | Liveness, package version, non-clinical development mode notice, and optional GoSmart Dictionary Service connectivity status. |
| `POST /api/v1/validations/file` | **Synchronous** | Accepts either `multipart/form-data` DICOM file stream upload **or** JSON `{ "file_path": "/local/path/file.dcm", "redact_phi": true }`. Executes the 4-stage pipeline immediately and returns `200 OK` with `run_id`, JSON compliance summary, `QualityGateSummary` counts, and download URLs for all 3 CSV reports. |
| `POST /api/v1/validations/batch` | **Asynchronous** | Accepts JSON `{ "directory_path": "/local/series/dir", "recursive": true, "redact_phi": true }` (or explicit list of local paths). Schedules background batch validation and returns `202 Accepted` with `job_id`, initial `PENDING`/`RUNNING` status, and polling URL. |
| `GET /api/v1/validations/jobs/{job_id}` | Sync | Returns batch job state (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`), processed/total instance counts, series-level summary (`QualityGateSummary` + boundary-slice diagnostics), and CSV report download URLs once `COMPLETED`. |
| `GET /api/v1/reports/{run_id}/{report_type}` | Sync | Streams `text/csv` attachment for `report_type` in `{ "iod", "elements", "pixels" }`. |
| `DELETE /api/v1/reports/{run_id}` | Sync | Deletes local CSV report directory for `run_id` prior to automatic TTL expiration. |

---

## 4. Four-Stage Validation Pipeline Architecture

### 4.1 Stage 1: DICOM Part-10 File Structure Conformance

Validates low-level file container framing per **DICOM PS3.10** and **PS3.5** before higher-level semantic checks:

1. **Preamble & Magic Prefix:** Verifies presence of the 128-byte file preamble followed by the exact 4-byte ASCII prefix `"DICM"` (flags legacy/non-Part-10 raw datasets lacking preamble/meta header).
2. **File Meta Information (`0002,xxxx`):**
   - Verifies Explicit VR Little Endian encoding of Group `0002` elements.
   - Validates presence and syntax of `FileMetaInformationGroupLength` (`0002,0000`), `FileMetaInformationVersion` (`0002,0001`), `MediaStorageSOPClassUID` (`0002,0002`), `MediaStorageSOPInstanceUID` (`0002,0003`), `TransferSyntaxUID` (`0002,0010`), and `ImplementationClassUID` (`0002,0012`).
   - Cross-checks Group `0002` Media Storage UIDs against dataset `SOPClassUID` (`0008,0016`) and `SOPInstanceUID` (`0008,0018`).
3. **Transfer Syntax & Stream Framing:**
   - Verifies Explicit vs. Implicit VR and Little vs. Big Endian byte ordering matches declared `TransferSyntaxUID`.
   - Detects premature EOF / truncated data elements, malformed undefined-length sequences (`SQ`) or items missing Sequence/Item Delimitation Items (`FFFE,E0DD` / `FFFE,E00D`), and out-of-order tag groups.

### 4.2 Stage 2: IOD & Macro Conformance Engine

Validates dataset structural completeness against **DICOM PS3.3** Composite IOD specifications resolved via `DictionaryClient`:

1. **SOP Class Resolution:** Maps `SOPClassUID` (`0008,0016`) to its normative `DicomCIOD` definition (`ImplementsCiodRelation`), flagging unknown, retired, or unsupported SOP Classes.
2. **Information Entity (IE) & Module Evaluation:**
   - Iterates all normative Modules (`HasModuleRelation`) with usage **Mandatory (`M`)**, **Conditional (`C`)**, or **User Optional (`U`)**.
   - Evaluates **Multi-frame & Current Frame Functional Group Macros** (`HasFuncGroupMacroRelation` within `SharedFunctionalGroupsSequence` `5200,9229` and `PerFrameFunctionalGroupsSequence` `5200,9230`) as well as nested **Attribute Macros** (`DicomMacro`).
3. **Conditionality Resolution Policy (Modules & Macros):**
   - **Structured Predicates:** When the Dictionary Service provides a machine-readable condition rule (e.g., tag equality/presence/modality/frame-count expression), `condition_evaluator` evaluates it deterministically against the dataset (`CONDITION_MET` -> treated as Mandatory; `CONDITION_NOT_MET` -> not required / prohibited as specified).
   - **Prose-Only Conditions:** When only free-text `conditional_statement` prose is available, the engine checks whether module/macro attributes are present and records condition evaluation as `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`), preserving the normative condition prose in the CSV report rather than guessing.

### 4.3 Stage 3: Data Element Conformance Engine

Validates every expected attribute from applicable Modules/Macros and every actual Data Element present in the dataset (recursively traversing `SQ` sequences using canonical colon-delimited attribute paths):

1. **Presence & Requirement Type (`1`, `1C`, `2`, `2C`, `3`):**
   - **Type `1`:** Must be present and have non-zero length / non-empty value (`FAIL` if missing or empty).
   - **Type `1C`:** Evaluated via structured predicate if available (`FAIL` if condition met and missing/empty); flagged `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) with presence noted when condition is prose-only.
   - **Type `2`:** Must be present; zero-length (`empty`) value is compliant (`FAIL` if tag absent).
   - **Type `2C`:** Conditional Type `2` following the same structured vs. prose-only evaluation policy.
   - **Type `3`:** Optional; absence is compliant, but if present, full VR/VM/length/value rules are enforced.
2. **Value Representation (`VR`):**
   - Compares dataset VR (Explicit VR) against normative dictionary VR(s), resolving polymorphic VRs (e.g., `US or SS` via `PixelRepresentation`, `OB or OW` via `BitsAllocated` / Transfer Syntax).
   - Validates lexical format per VR (`DA`, `TM`, `DT`, `AS`, `IS`, `DS`, `CS`, `UI`, `PN`, `UR`, `AE`, numeric binary widths).
3. **Value Multiplicity (`VM`), Length & Character Set:**
   - Validates actual item/backslash-delimited multiplicity against normative VM (`1`, `1-n`, `2`, `2-2n`, `3`, etc.) whenever value length > 0.
   - Enforces VR maximum character/byte length limits, UI odd-length null padding (`0x00`) vs. space padding (`0x20`), and character decoding consistency against `SpecificCharacterSet` (`0008,0005`).
4. **Value Domain & Coded Terminology:**
   - Validates **Enumerated Values** (`FAIL` on mismatch) and **Defined Terms** (`WARN` / informational extension notice per PS3.5).
   - Validates Code Sequence Macros (`0008,0100` `CodeValue`, `0008,0102` `CodingSchemeDesignator`, `0008,0104` `CodeMeaning`) against Baseline or Defined **Context Groups (`CID`)** from the Dictionary Service.
5. **Private Tags & Unexpected Standard Tags:**
   - Verifies odd-group Private Data Elements have a valid reserving **Private Creator** element (`gggg,0010`–`gggg,00FF`) in the same block (`PRIVATE_TAG_UNRESERVED` failure if unreserved).
   - Flags standard elements present in the dataset that are outside the declared SOP Class IOD (`STANDARD_ELEMENT_NOT_IN_IOD` warning/info).

### 4.4 Stage 4: Deterministic Pixel Decoding & Frame Integrity Gate (`ImageQualityGate`)

Executes deterministic signal-processing and geometric verification in **under 1 ms per 2D frame** using `pydicom` decoders and vectorized `NumPy` operations (no VLM/LLM calls in v1):

#### A. Transfer Syntax Decoding & Buffer Geometry Verification
1. **Supported Transfer Syntaxes:** Uncompressed (Implicit VR Little Endian, Explicit VR Little/Big Endian) and encapsulated compressed streams (RLE Lossless, JPEG Baseline/Extended/Lossless, JPEG-LS Lossless/Near-Lossless, JPEG 2000 Lossless/Lossy, HTJ2K) via local native decoder plugins (`pylibjpeg`, `pylibjpeg-libjpeg`, `pylibjpeg-openjpeg`, `pylibjpeg-rle`, `pillow`).
2. **Metadata-to-Buffer Consistency:**
   - Validates `Rows` (`0028,0010`), `Columns` (`0028,0011`), `NumberOfFrames` (`0028,0008`), `SamplesPerPixel` (`0028,0002`), `PhotometricInterpretation` (`0028,0004`), `PlanarConfiguration` (`0028,0006`), `BitsAllocated` (`0028,0100`), `BitsStored` (`0028,0101`), `HighBit` (`0028,0102`), and `PixelRepresentation` (`0028,0103`).
   - For uncompressed `PixelData`, checks exact byte length against `Rows * Columns * SamplesPerPixel * (BitsAllocated / 8) * NumberOfFrames` (accounting for even-byte padding and `BitsAllocated=1` bit-packing) and tests hardware row-stride alignment divisors (4/8/16-byte padding) on mismatch.

#### B. Frame-Level Defect Taxonomy & Signal-Processing Checks (`ImageQualityGate`)

| Defect Code | Target Frames | Deterministic Detection Mechanism | Default Gate Status |
| :--- | :--- | :--- | :--- |
| `DECODE_FAILURE` | All | Encapsulated bitstream decompression exception or truncated frame buffer. | `BAD` |
| `DIMENSION_MISMATCH` | All | Decoded array shape `(frames, rows, cols[, samples])` disagrees with DICOM Pixel Module tags. | `BAD` |
| `ALL_BLACK` | Grayscale & Color | Polarity-aware (`MONOCHROME1` inverted vs. `MONOCHROME2`) and `BitsStored`/signed-rail-aware check where $\ge 99.5\%$ of pixels fall within $1\%$ of the black rail. | `BAD` *(context-adjusted at series level)* |
| `ALL_WHITE` | Grayscale & Color | Polarity- and `BitsStored`-aware check where $\ge 99.5\%$ of pixels fall within $1\%$ of the white rail (detector saturation or `0xFF` fill). | `BAD` |
| `UNIFORM_GRAY` | Grayscale & Color | Inter-percentile dynamic range $(P_{99} - P_{1}) \le \text{rail tolerance}$ (flat test buffer or signed `-1` `0xFFFF` fill). | `BAD` |
| `WHITE_NOISE` | Non-uniform | Lag-1 horizontal spatial autocorrelation $r_1 < 0.15$ **and** MSB (16-bit) or full-byte (8-bit) Shannon entropy $> 7.2$ bits (compressed stream or swapped endianness read as raw pixels). | `BAD` |
| `HORIZONTAL_SYNC_ERROR` | Non-uniform | 1D FFT adjacent-row cross-correlation across active rows shows non-zero lag peak ratio $> 1.35$ with $|\text{row\_shift\_px}| \ge 2$ (column-count / row-stride mismatch; emits exact stride offset hint). | `BAD` |
| `PLANAR_CONFIG_MISMATCH` | 3-Channel (`SamplesPerPixel=3`) | Inter-channel R/G correlation $< 0.25$ or period-3 horizontal FFT spike $> 8.0$ (interleaved `RGBRGB` read as planar `RRR...GGG...` or vice versa). | `BAD` |
| `RGB_DECODED_AS_YBR` | 3-Channel | $> 15\%$ of pixels exhibit dark R/B ($<30$) paired with neon-green G ($95\text{–}175$), caused by applying a redundant YBR-to-RGB matrix to already-RGB data. | `BAD` |
| `YBR_RAW_AS_RGB` | 3-Channel | $> 15\%$ of pixels sit near raw BT.601 black `(Y<30, Cb≈128, Cr≈128)` rendered directly as teal RGB without color conversion. | `BAD` |
| `RGB_BGR_SWAP_SUSPECT` | 3-Channel (`ES`, `XC`, `VL`, `GM`, `SM`) | Chromatic foreground pixels show `mean(B) / mean(R) > 1.30` with no structural color defects; flagged for human review due to possible blue surgical drapes/dyes. | `SUSPECT` |

Frames with zero defects receive `GateStatus.GOOD`.

#### C. Series-Level Aggregation Rules
When validating a multi-slice series or multi-frame volume in batch mode, series aggregation evaluates spatial `InstanceNumber` / frame ordering:
- **Benign Boundary Air Slices:** If `ALL_BLACK` occurs **exclusively** on leading/trailing boundary slices (first/last $\le 2$ slices of a `CT`/`MR`/`PT` volume) while interior slices are `GOOD`, boundary frames are annotated as `BOUNDARY_AIR_SLICE` (`WARN` / informational) rather than failing the series.
- **Series Corruption:** Interior slice dropouts or $> 30\%$ `ALL_BLACK` / `ALL_WHITE` frames across a series remain `BAD`.

---

## 5. GoSmart Dictionary Service Integration & Caching

`gosmart-dck` accesses the DICOM standard knowledge graph strictly over HTTP via an abstract `DictionaryClient` `Protocol`:

### 5.1 Abstract Client Contract (`DictionaryClient`)
- `get_health() -> DictionaryServiceStatus` — Returns service availability and active DICOM standard edition/version identifier.
- `get_ciod_specification(sop_class_uid: str) -> CiodSpecification | None` — Resolves `DicomSOPClass -> DicomCIOD`, returning Information Entities, Module usages (`M`/`C`/`U`), Functional Group Macros (`Multi-frame`/`Current Frame`), nested Macro references, and structured/prose conditions.
- `get_container_elements(container_id: str) -> list[ElementRequirementSpec]` — Returns `UsesElementRelation` attribute specifications (`path`, `tag`, `requirement_type`, structured predicates / prose descriptions, standard reference URLs) for a `DicomModule` or `DicomMacro`.
- `get_element_dictionary_entry(tag: str) -> ElementDictionaryEntry | None` — Returns normative `VR`, `VM`, keyword, retired status, Enumerated Values / Defined Terms, and `DicomConfidentialityProfile` (PS3.15) flags.
- `get_context_group(cid: str) -> ContextGroupSpecification | None` — Returns coded concepts and extensibility for `CID` validation.

### 5.2 Outbound Authentication, Resilience & In-Memory Caching
- **Outbound Client Authentication:** Supports optional outbound API key (`gs_dict_*` via `X-API-Key` or `Authorization: Bearer`) configured via `SecretStr` (`GOSMART_DCK_DICTIONARY_API_KEY`) when calling a protected GoSmart Dictionary Service instance.
- **Timeouts & Retries:** Configurable `httpx` connect/read timeout (`GOSMART_DCK_DICTIONARY_TIMEOUT_SEC=10.0`) and bounded retry with exponential backoff on transient network/`502`/`503`/`504` responses.
- **Version-Keyed LRU + TTL Cache:** `InMemoryDictionaryCache` caches CIOD, Module, Macro, Element, and CID lookups keyed by `(dictionary_version, resource_key)` (`DICTIONARY_CACHE_MAX_SIZE=2048`, `DICTIONARY_CACHE_TTL_SEC=3600`). Validating a 2,000-slice CT series performs only one Dictionary HTTP lookup per unique SOP Class and Module set.
- **Unit Test Isolation:** All `tests/unit/` tests inject an in-memory `MockDictionaryClient` seeded with deterministic fixtures—never requiring a live GoSmart Dictionary Service or Neo4j instance.

---

## 6. Reporting Schemas, Local Storage & Security Boundaries

### 6.1 Generated CSV Report Schemas

Every validation run (`run_id` / `job_id`) produces three UTF-8 CSV files (`RFC 4180` compliant) in `GOSMART_DCK_REPORT_DIR/{run_id}/`:

1. **`iod_compliance.csv`**
   - Columns: `run_id`, `instance_uid`, `series_uid`, `file_name`, `sop_class_uid`, `ciod_name`, `information_entity`, `container_type` (`MODULE` | `FUNC_GROUP_MACRO` | `MACRO`), `container_name`, `usage` (`M` | `C` | `U`), `condition_type` (`NONE` | `STRUCTURED` | `PROSE`), `condition_statement`, `condition_eval` (`NA` | `MET` | `NOT_MET` | `CONDITIONAL_UNVERIFIED`), `present` (`true` | `false`), `compliance_status` (`PASS` | `FAIL` | `WARN` | `CONDITIONAL_UNVERIFIED`), `finding_detail`.
2. **`element_compliance.csv`**
   - Columns: `run_id`, `instance_uid`, `module_or_macro`, `attribute_path`, `tag`, `keyword`, `is_private`, `requirement_type` (`1` | `1C` | `2` | `2C` | `3` | `PRIVATE` | `UNEXPECTED`), `condition_eval`, `present`, `expected_vr`, `actual_vr`, `expected_vm`, `actual_vm`, `value_byte_length`, `display_value` *(masked when PHI redaction is active)*, `phi_redacted` (`true` | `false`), `compliance_status` (`PASS` | `FAIL` | `WARN` | `CONDITIONAL_UNVERIFIED`), `error_codes`, `finding_detail`.
3. **`pixel_compliance.csv`**
   - Columns: `run_id`, `instance_uid`, `series_uid`, `modality`, `transfer_syntax_uid`, `frame_index`, `rows`, `columns`, `samples_per_pixel`, `bits_allocated`, `bits_stored`, `photometric_interpretation`, `decode_status` (`OK` | `ERROR`), `gate_status` (`GOOD` | `SUSPECT` | `BAD`), `series_context_note`, `defect_codes`, `lag1_corr`, `msb_entropy`, `shift_ratio`, `row_shift_px`, `rg_corr`, `period3_spike`, `neon_green_frac`, `teal_bg_frac`, `blue_to_red_ratio`, `remediation_hint`.

### 6.2 JSON Summary Response
Both the synchronous single-file endpoint and completed batch job endpoint return a structured JSON envelope containing:
- `run_id` / `job_id`, `created_at`, `expires_at`, `dictionary_version`, `phi_redacted`.
- Aggregate counts: `instances_evaluated`, `part10_valid_count`, `iod_pass_count`, `iod_fail_count`, `conditional_unverified_count`, `element_fail_count`, `element_warn_count`.
- Embedded `QualityGateSummary` (`total_evaluated`, `good_count`, `suspect_count`, `bad_count`, `defect_breakdown`, `flagged_images`).
- `report_urls`: `{ "iod_csv": "/api/v1/reports/{run_id}/iod", "element_csv": "/api/v1/reports/{run_id}/elements", "pixel_csv": "/api/v1/reports/{run_id}/pixels" }`.

### 6.3 Artifact Lifecycle, PHI Protection & Reverse-Proxy Security Model
- **TTL Report Sweeper:** CSV artifacts are written atomically (write-to-temp then rename) under `GOSMART_DCK_REPORT_DIR` (default `./reports`) and purged automatically after `GOSMART_DCK_REPORT_TTL_SEC` (default `86400` seconds / 24 hours) by a periodic background task, or immediately via `DELETE /api/v1/reports/{run_id}`.
- **Configurable PHI Redaction (`GOSMART_DCK_REDACT_PHI`):**
  - Enabled (`True`) by default and configurable globally or per validation request.
  - Validation of VR, VM, length, character set, and non-empty presence always runs on the real in-memory attribute value first; before serializing `display_value` to `element_compliance.csv`, any element flagged by `DicomConfidentialityProfile` (DICOM PS3.15 Basic Application Level Confidentiality Profile) or matching identifying patient/institution/accession/UID tags is replaced with `"[REDACTED]"`.
- **Network & Reverse-Proxy Security Boundary:**
  - Default FastAPI bind address is `127.0.0.1` (loopback only).
  - **Inbound API security is outside `gosmart-dck`'s scope:** When deployed on an internal engineering network, TLS termination, client authentication/authorization, rate limiting, and IP filtering are expected to be enforced by an external reverse web proxy such as **LiteSpeed** or **Nginx** fronting the local `127.0.0.1` Uvicorn socket.
  - Strict local input root allowlisting (`GOSMART_DCK_ALLOWED_INPUT_DIRS`) and upload stream size limits (`GOSMART_DCK_MAX_UPLOAD_MB=512`) protect local disk and memory inside the application boundary.

---

## 7. Observability & Auto-Rotating Application Structured Logging

`gosmart-dck` implements the exact GoSmart ecosystem structured logging architecture (`structlog` + Python `logging` `ProcessorFormatter`), matching `gosmart-dictionary-service`:

### 7.1 Structured Logging Pipeline (`gosmart_dck.core.logging`)
- **Core Stack:** `structlog` (`>=26.1.0`) configured with `LoggerFactory()`, `BoundLogger`, `cache_logger_on_first_use=True`, and `ProcessorFormatter.wrap_for_formatter`.
- **Shared Pre-Chain Processors:**
  1. `merge_contextvars` (`bind_log_context`, `unbind_log_context`, `clear_log_context` binding `request_id`, `run_id`, `job_id`, `sop_class_uid`, and `modality`).
  2. `structlog.stdlib.add_logger_name` and `structlog.stdlib.add_log_level`.
  3. `structlog.stdlib.PositionalArgumentsFormatter()`.
  4. `structlog.processors.TimeStamper(fmt="iso", utc=True)` (UTC ISO-8601 timestamps).
  5. `structlog.processors.StackInfoRenderer()`, `format_exc_info`, and `UnicodeDecoder()`.
- **Console Handler (`StreamHandler`):** Supports `LOG_FORMAT="json"` (`JSONRenderer`, default) or `LOG_FORMAT="console"` (`ConsoleRenderer(colors=True)` for local interactive development).
- **Auto-Rotating File Handler (1-Week Default):**
  - Enabled when `LOG_TO_FILE=True` (default), writing UTF-8 JSON Lines (`JSONRenderer`) to `Path(LOG_DIR) / LOG_FILE` (default `./logs/gosmart_dck.log`).
  - Uses `logging.handlers.TimedRotatingFileHandler` with:
    - `when="D"`
    - `interval=LOG_ROTATION_DAYS` (**default `7` — 1-week auto-rotation**)
    - `backupCount=LOG_BACKUP_COUNT` (**default `8` rotated weekly archive files**)
    - `encoding="utf-8"`
- **Framework Logger Unification:** `setup_logging()` clears duplicate handlers and sets `propagate = True` for `uvicorn`, `uvicorn.error`, `uvicorn.access`, `fastapi`, `httpx`, and `pydicom` so all HTTP access, client, and application events flow through the single structured JSON pipeline.
- **Graphite In-Process SDK Coexistence:** Library modules obtain loggers solely via `get_logger(__name__)` without calling `setup_logging()` at import time. When imported inside **GoSmart Graphite**, `gosmart_dck` emits structured events seamlessly into Graphite's active logging configuration; `setup_logging()` is invoked automatically only by the standalone `gosmart_dck.main` FastAPI lifespan.
- **Zero-PHI Log Policy:** Log statements and exception handlers are prohibited from emitting raw DICOM attribute values, patient names/IDs, or unmasked patient-identifying file contents into log records.

---

## 8. Configuration Settings Reference (`GOSMART_DCK_*`)

| Setting (`GOSMART_DCK_<NAME>`) | Default | Description |
| :--- | :--- | :--- |
| `HOST` | `"127.0.0.1"` | FastAPI bind host (loopback-only by default; use LiteSpeed/Nginx reverse proxy if fronting internally). |
| `PORT` | `8082` | FastAPI HTTP listen port. |
| `API_V1_PREFIX` | `"/api/v1"` | REST API v1 router prefix. |
| `ALLOWED_INPUT_DIRS` | `["."]` | Allowlisted local directory roots permitted for `file_path` / `directory_path` API requests. |
| `MAX_UPLOAD_MB` | `512` | Maximum permitted multipart DICOM file upload size in MiB. |
| `REPORT_DIR` | `"./reports"` | Local directory where per-run CSV compliance reports are written. |
| `REPORT_TTL_SEC` | `86400` | Retention TTL in seconds (default 24h) before generated CSV report folders are auto-purged. |
| `REDACT_PHI` | `True` | Mask PS3.15 / PHI attribute values as `[REDACTED]` in `element_compliance.csv`. |
| `DICTIONARY_BASE_URL` | `"http://127.0.0.1:8081"` | Base URL of the GoSmart Dictionary Service REST API. |
| `DICTIONARY_API_KEY` | `None` | Optional outbound `SecretStr` API key (`gs_dict_*`) or Bearer token for GoSmart Dictionary Service. |
| `DICTIONARY_TIMEOUT_SEC` | `10.0` | HTTP request timeout in seconds for Dictionary Service calls. |
| `DICTIONARY_CACHE_MAX_SIZE` | `2048` | Max entries in the in-memory LRU Dictionary specification cache. |
| `DICTIONARY_CACHE_TTL_SEC` | `3600` | TTL in seconds for cached Dictionary specifications. |
| `LOG_LEVEL` | `"INFO"` | Application log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). |
| `LOG_FORMAT` | `"json"` | Console stream output format (`"json"` or `"console"`). |
| `LOG_TO_FILE` | `True` | Enable auto-rotating JSON Lines file logging. |
| `LOG_DIR` | `"./logs"` | Local directory for rotating application log files. |
| `LOG_FILE` | `"gosmart_dck.log"` | Base filename for the active structured log file. |
| `LOG_ROTATION_DAYS` | `7` | Auto-rotate log files every $N$ days (**1-week default**). |
| `LOG_BACKUP_COUNT` | `8` | Number of rotated 7-day log archive files to retain. |

---

## 9. SRS Traceability Bridge (`gsdck_000_software_requirements_spec.md`)

| SRS Section | Requirement Coverage | Source Architecture Section |
| :--- | :--- | :--- |
| **REQ-FUN (`001`–`017`)** | Part-10 framing (`001`), CIOD/Module (`002`), Macros (`003`), Conditionality/`CONDITIONAL_UNVERIFIED` (`004`), Element Types (`005`), VR/VM/Length/Charset (`006`), Domains/CID/Private Tags (`007`), Transfer Syntax decoding (`008`), Grayscale/Structural `ImageQualityGate` (`009`), 3-Channel Color checks (`010`), Series boundary slices (`011`), CSV & JSON reporting (`012`), Sync/Async execution (`013`), TTL cleanup (`014`), `structlog` (`015`), 7-day log rotation (`016`), Pydantic v2 `GOSMART_DCK_` config (`017`). | Sections 3, 4, 6, 7, 8 |
| **REQ-INT (`001`–`003`)** | Graphite Python SDK (`001`), FastAPI `APIRouter` (`002`), `DictionaryClient` REST abstraction without Neo4j (`003`). | Sections 2, 3, 5 |
| **REQ-PERF (`001`–`004`)** | `< 1 ms` NumPy frame gate (`001`), Version-keyed LRU/TTL cache (`002`), Bounded batch memory & `< 100 ms` status latency (`003`), Malformed input containment (`004`). | Sections 4.4, 5.2 |
| **REQ-SEC (`001`–`007`)** | Local-only residency & loopback default (`001`), Path sandboxing & upload ceiling (`002`), PS3.15 CSV redaction (`003`), Zero-PHI logging (`004`), Outbound Dictionary `SecretStr` & LiteSpeed/Nginx reverse-proxy security delegation (`005`), Development-only/non-clinical/non-public & Apache-2.0 disclaimers (`006`), Read-only source preservation (`007`). | Sections 1.1, 5.2, 6.3, 7, 8 |

---

## 10. Future Roadmap

1. **DICOM Conformance Statement (DCS) Verification:**
   - Ingest vendor DICOM Conformance Statements (PDF/Markdown/structured text) and automatically cross-verify claimed SOP Classes, Transfer Syntaxes, IOD Modules, Private Elements, and Attribute Coercion rules against empirical DICOM study datasets.
2. **Optional Tier-2 Multimodal LLM (VLM) Triage & Root-Cause Diagnostics:**
   - Pluggable, opt-in exception-handling branch exclusively for `GateStatus.SUSPECT` frames (e.g., side-by-side original vs. channel-swapped PNG verification for `RGB_BGR_SWAP_SUSPECT`, 3x3 VOI-LUT contact-sheet triage for low-autocorrelation ultrasound/PET series, and header-aware root-cause synthesis) subject to explicit PHI/de-identification governance.

---

## License

Copyright (c) 2026, GoSmart Health. Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
