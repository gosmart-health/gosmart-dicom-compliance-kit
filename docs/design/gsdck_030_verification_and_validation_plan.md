# Verification & Validation Plan (VVP)

**Document ID:** VVP-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Standard Alignment:** IEC 62304 Clause 5.5 – 5.7, FDA 21 CFR 820.30(f)(g), FDA Software Validation Guidance  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Scope & Strategy

This Verification & Validation Plan (VVP) defines the automated verification strategy, test environment, and acceptance criteria for **`gosmart-dicom-compliance-kit` (`gosmart-dck`)**, verifying all 31 software requirements in [`gsdck_000_software_requirements_spec.md`](./gsdck_000_software_requirements_spec.md) (`SRS-GSDCK-001`) and all 10 hazard mitigations in [`gsdck_020_hazard_analysis_risk_management.md`](./gsdck_020_hazard_analysis_risk_management.md) (`RMF-GSDCK-001`).

> **Intended Use Note:** `gosmart-dck` is strictly a **software development and engineering QA tool** distributed under the **Apache License 2.0** (`"AS IS"`), **not intended for clinical production use** or public network deployment (`REQ-SEC-006`).

### 1.1 Verification Tiers & TDD Discipline
1. **Static Analysis & Formatting Gate:** Every change must pass `uv run ruff check .` and `uv run ruff format --check .` with zero warnings or errors.
2. **Self-Contained Unit & Subsystem Verification (`tests/unit/`):**
   - Modular, stateless test-driven tests using synthetic in-memory Part-10 DICOM binaries, synthetic NumPy pixel defect arrays, temporary directories (`tmp_path`), and an injected `MockDictionaryClient`.
   - Zero reliance on live GoSmart Dictionary Service instances, Neo4j databases, external networks, or real patient PHI.
3. **API & SDK Contract Verification (`tests/unit/test_api_*.py`, `tests/unit/test_sdk.py`):**
   - FastAPI `TestClient` / `httpx.AsyncClient` verification of synchronous single-file validation, asynchronous `job_id` batch polling, CSV report downloads, path-traversal sandboxing, upload ceilings, and startup/OpenAPI disclaimers.
4. **Performance & Fault-Containment Verification (`tests/unit/test_pixel_gate_perf.py`, `tests/unit/test_fault_containment.py`):**
   - Verifies `< 1.0 ms` mean frame evaluation latency on $512 \times 512$ frames, Dictionary LRU/TTL single-fetch behavior across multi-slice batches, and crash-free handling of truncated/corrupted inputs.

---

## 2. Test Execution Environment & Tooling

- **Runtime & Package Manager:** Python `>=3.14`, managed deterministically via `uv` (`uv.lock`).
- **Test Runner & Linter:** `pytest>=9.2.0`, `ruff>=0.17.5`.
- **Standard Execution Commands:**
  ```bash
  uv run ruff check .
  uv run ruff format --check .
  uv run pytest tests/unit --verbose
  ```

---

## 3. Verification Protocol Matrix

| Test Case ID | Test Category | Target Subsystem / Requirement | Verification Procedure & Acceptance Criteria | Automated Test Reference |
| :--- | :--- | :--- | :--- | :--- |
| **TC-PKG-001** | Unit (Smoke) | Package & FastAPI Metadata / `REQ-INT-002` | Import `gosmart_dck` and inspect FastAPI `app.title`, `app.version`, and `/health` route registration. Verify non-empty semantic version and valid app initialization. | `tests/unit/test_package.py` *(Implemented)* |
| **TC-P10-001** | Unit | `Part10Validator` / `REQ-FUN-001`, `HAZ-001` | Feed valid Part-10 DICOM stream vs. streams missing 128-byte preamble/`"DICM"` prefix, missing Group `0002` tags, or mismatched Group `0002` vs. `(0008,0016)`/`(0008,0018)` UIDs. Verify exact `PASS` vs. `FAIL` diagnostics. | `tests/unit/test_part10_and_conditions.py` *(Implemented)* |
| **TC-P10-002** | Unit | `Part10Validator` / `REQ-FUN-001`, `HAZ-001` | Supply datasets with Explicit/Implicit VR mismatch against `TransferSyntaxUID`, missing `SQ` delimiters (`FFFE,E0DD`), and truncated EOF bytes. Verify deterministic `FAIL` capture without unhandled exceptions. | `tests/unit/test_part10_and_conditions.py` *(Implemented)* |
| **TC-IOD-001** | Unit | `IodValidator` / `REQ-FUN-002`, `HAZ-001` | Validate synthetic CT/MR datasets against `MockDictionaryClient` CIOD specs. Verify mandatory (`M`), conditional (`C`), and optional (`U`) Module presence/absence reporting and unknown/retired SOP Class detection. | `tests/unit/test_iod_and_element_service.py` *(Implemented)* |
| **TC-IOD-002** | Unit | `IodValidator` (Macros) / `REQ-FUN-003`, `HAZ-001` | Validate Multi-frame datasets containing `SharedFunctionalGroupsSequence` (`5200,9229`), `PerFrameFunctionalGroupsSequence` (`5200,9230`), and nested Attribute Macros. Verify macro compliance rows in `iod_compliance.csv`. | `tests/unit/test_iod_and_element_service.py` *(Implemented)* |
| **TC-IOD-003** | Unit | `ConditionEvaluator` / `REQ-FUN-004`, `HAZ-002` | Evaluate structured condition rules (`MET` vs. `NOT_MET`) alongside prose-only `conditional_statement` modules and `1C`/`2C` elements. Verify prose-only items emit `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) with condition text preserved. | `tests/unit/test_part10_and_conditions.py` *(Implemented)* |
| **TC-ELM-001** | Unit | `ElementValidator` (Types & `SQ`) / `REQ-FUN-005`, `HAZ-001` | Traverse nested `SQ` sequences using colon-delimited paths. Verify Type `1` (missing or empty -> `FAIL`), Type `2` (empty -> `PASS`, missing -> `FAIL`), Type `1C`/`2C`, and Type `3` rules. | `tests/unit/test_iod_and_element_service.py` *(Implemented)* |
| **TC-ELM-002** | Unit | `ElementValidator` (VR/VM/Length/Charset) / `REQ-FUN-006`, `HAZ-001` | Test polymorphic VRs (`US or SS`, `OB or OW`), invalid `DA`/`TM`/`UI`/`DS`/`IS` syntax, VM multiplicity violations, over-length values, improper padding, and `SpecificCharacterSet` mismatches. Verify `FAIL` codes. | `tests/unit/test_iod_and_element_service.py` *(Implemented)* |
| **TC-ELM-003** | Unit | `ElementValidator` (Domains, CID & Private) / `REQ-FUN-007`, `HAZ-001` | Test Enumerated Value violation (`FAIL`), Defined Term extension (`WARN`), `CID` code sequence lookup, orphan odd-group private tag without `gggg,0010`–`00FF` creator (`PRIVATE_TAG_UNRESERVED`), and out-of-IOD standard tag (`STANDARD_ELEMENT_NOT_IN_IOD`). | `tests/unit/test_iod_and_element_service.py` *(Implemented)* |
| **TC-PIX-001** | Unit | `PixelDecoder` / `REQ-FUN-008`, `HAZ-003` | Verify active decoders across all 16 Transfer Syntaxes (uncompressed, RLE, JPEG Baseline/Extended/Lossless/SV1, JPEG-LS, JPEG 2000, HTJ2K), round-trip compressed grayscale/color/multi-frame payloads, raw byte-length stride padding detection (`DIMENSION_MISMATCH`), and corrupt compressed bitstream containment (`DECODE_FAILURE`). | `tests/unit/test_pixel_gate_service.py` *(Implemented)* |
| **TC-PIX-002** | Unit | `ImageQualityGate` (Rails & Polarity) / `REQ-FUN-009`, `HAZ-003` | Synthesize 8-bit, 12-bit (`BitsStored=12`), and signed 16-bit frames under both `MONOCHROME2` and `MONOCHROME1`. Verify accurate `ALL_BLACK`, `ALL_WHITE`, and `UNIFORM_GRAY` classification including $0.5\%$ hot-pixel/overlay tolerance. | `tests/unit/test_pixel_gate_service.py` *(Implemented)* |
| **TC-PIX-003** | Unit | `ImageQualityGate` (Noise & Row Sync) / `REQ-FUN-009`, `HAZ-003` | Synthesize pseudo-random noise frames and row-stride-shifted anatomical phantom frames ($\Delta x = +4\text{ px/row}$). Verify `WHITE_NOISE` and `HORIZONTAL_SYNC_ERROR` detection with exact `-4 px/row` stride remediation hint. | `tests/unit/test_pixel_gate_service.py` *(Implemented)* |
| **TC-PIX-004** | Unit | `ImageQualityGate` (3-Channel Color) / `REQ-FUN-010`, `HAZ-003` | Synthesize planar/interleaved mismatched buffers, double-YBR neon-green frames, raw-YBR teal frames, and BGR-swapped endoscopy (`ES`) frames. Verify `PLANAR_CONFIG_MISMATCH`, `RGB_DECODED_AS_YBR`, `YBR_RAW_AS_RGB` (`BAD`), and `RGB_BGR_SWAP_SUSPECT` (`SUSPECT`). | `tests/unit/test_pixel_gate_service.py` *(Implemented)* |
| **TC-PIX-005** | Unit | `SeriesBoundaryAggregator` / `REQ-FUN-011`, `HAZ-003` | Evaluate a multi-slice synthetic CT series with edge air slices (`GOOD` interior) vs. interior `ALL_BLACK` slice. Verify `BOUNDARY_AIR_SLICE` warning on edge air slices and `BAD` failure on interior corruption. | `tests/unit/test_pixel_gate_service.py`, `tests/unit/test_report_and_compliance.py` *(Implemented)* |
| **TC-RPT-001** | Unit | Inline `CsvReportStreams` & Summary / `REQ-FUN-012` | Execute full validation run and inspect inline UTF-8 RFC 4180 `iod_csv`, `element_csv`, and `pixel_csv` strings inside `ValidateRunResponse.results` with zero local file paths exposed. | `tests/unit/test_report_and_compliance.py`, `tests/unit/test_api_validate.py` *(Implemented)* |
| **TC-RPT-002** | Unit | `StorageManager` TTL & Capacity Eviction / `REQ-FUN-014`, `HAZ-004`, `HAZ-007` | Register resources in `StorageManager`, simulate expired `STORAGE_TTL_SEC`, `STORAGE_MAX_ITEMS`, and `STORAGE_MAX_MEMORY_MB` bounds, test `release_dataset()`, and invoke `delete_run(run_id)`. Verify expired/over-capacity items are purged while active `ANALYZING` items remain protected. | `tests/unit/test_storage_manager.py` *(Implemented)* |
| **TC-LOG-001** | Unit | `structlog` & SDK Coexistence / `REQ-FUN-015`, `HAZ-010` | Import `gosmart_dck` and verify host root logger handlers are unmodified; then run `setup_logging()`, bind `request_id`/`run_id` via `bind_log_context`, and verify UTC ISO-8601 JSON log emission. | `tests/unit/test_logging.py` *(Implemented)* |
| **TC-LOG-002** | Unit | 7-Day Log Auto-Rotation / `REQ-FUN-016`, `HAZ-004` | Initialize `setup_logging()` with default `Settings`. Inspect attached `TimedRotatingFileHandler` and assert `when == "D"`, `interval == 7 * 86400` (7 days), `backupCount == 8`, and UTF-8 JSONL output. | `tests/unit/test_logging.py` *(Implemented)* |
| **TC-CFG-001** | Unit | `Settings` & Pydantic Schemas / `REQ-FUN-017`, `HAZ-008` | Load `Settings` with `GOSMART_DCK_*` env overrides and invalid types. Verify prefix parsing, default values (`HOST="127.0.0.1"`, `ALLOW_REMOTE_URIS=True`, `LOG_ROTATION_DAYS=7`, `REDACT_PHI=True`), and `ValidationError` on invalid inputs. | `tests/unit/test_config.py` *(Implemented)* |
| **TC-SDK-001** | Unit | Graphite Python SDK / `REQ-INT-001`, `HAZ-010` | Call `ComplianceValidator.validate_file` and `validate_batch` using `Path`, `bytes`, and `BytesIO` inputs without starting FastAPI. Verify returned Pydantic v2 models and CSV outputs. | `tests/unit/test_report_and_compliance.py` *(Implemented)* |
| **TC-API-001** | Unit (API) | Unified `/api/v1/validate` Multipart, URI & Combined Ingest / `REQ-INT-002`, `REQ-FUN-012`, `REQ-FUN-013` | `POST /api/v1/validate` with multipart `files`, JSON `uris` (local `file://` + mocked `https://`), and combined multipart `files` + `uris`; verify `GET /api/v1/validate/{run_id}`, `DELETE /api/v1/validate/{run_id}`, best-effort preamble warnings, partial batch continuation, inline `csv_streams`, and in-memory `pydicom.Dataset` storage. | `tests/unit/test_api_validate.py`, `tests/unit/test_ingest_service.py` *(Implemented)* |
| **TC-API-002** | Integration (API) | Multi-Item Batch Analysis & Live GoSmart Sample Verification / `REQ-FUN-013`, `REQ-INT-002`, `HAZ-007` | Execute single and multi-slice series validation across all 22 permanent GoSmart CR, MR, US, and CT sample URLs via `/api/v1/validate`, `GET /api/v1/validate/{run_id}`, and `DELETE /api/v1/validate/{run_id}`; verify inline CSV completion and dataset release. | `tests/unit/test_api_validate.py`, `tests/integration/test_live_gosmart_samples.py` *(Implemented)* |
| **TC-DIC-001** | Unit | `HttpDictionaryClient` Abstraction / `REQ-INT-003`, `HAZ-009` | Mock `httpx.MockTransport` responses including transient `503` and timeout faults. Verify bounded retries, timeout handling, zero Neo4j imports across `src/gosmart_dck`, and clean mock injection. | `tests/unit/test_dictionary_service.py` *(Implemented)* |
| **TC-DIC-002** | Unit | `InMemoryDictionaryCache` / `REQ-PERF-002`, `HAZ-009` | Validate instances through `InMemoryDictionaryCache`. Verify underlying client is queried once per SOP Class/Module/Element and cache invalidates when `dictionary_version` or TTL changes. | `tests/unit/test_dictionary_service.py` *(Implemented)* |
| **TC-PRF-001** | Benchmark | Sub-Millisecond Frame Gate / `REQ-PERF-001`, `HAZ-007` | Benchmark `ImageQualityGate.evaluate_frame` across 200 pre-decoded $512 \times 512$ frames. Verify mean execution latency is $< 1.0\text{ ms}$ per frame. | `tests/unit/test_pixel_gate_service.py` *(Functional Implemented)* |
| **TC-PRF-003** | Unit | Bounded Batch Frame Memory / `REQ-PERF-003`, `HAZ-007` | Inspect `FrameAssessment` / `BatchValidationResult` and `StorageManager.release_dataset()` after multi-slice batch execution and verify raw `np.ndarray` pixel buffers and released `Dataset` objects are reclaimed. | `tests/unit/test_storage_manager.py`, `tests/unit/test_api_validate.py` *(Implemented)* |
| **TC-PRF-004** | Unit | Malformed Input & Best-Effort Continuation / `REQ-PERF-004`, `HAZ-008` | Feed random binary garbage, zero-byte files, headerless DICOM streams, deeply nested broken `SQ` tags, and truncated bitstreams into ingest/SDK/REST endpoints. Verify headerless DICOM warns & continues while garbage produces per-item `FAILED` without stopping sibling items or crashing. | `tests/unit/test_ingest_service.py`, `tests/unit/test_part10_and_conditions.py`, `tests/unit/test_pixel_gate_service.py` *(Implemented)* |
| **TC-SEC-001** | Unit | Ephemeral Processing & Loopback Bind / `REQ-SEC-001`, `HAZ-006` | Verify default `Settings().HOST == "127.0.0.1"` and assert zero local filesystem paths are leaked in REST JSON responses. | `tests/unit/test_config.py`, `tests/unit/test_api_validate.py` *(Implemented)* |
| **TC-SEC-002** | Unit (API) | Path Sandboxing, Remote URI Policy & Streaming Ceilings / `REQ-SEC-002`, `HAZ-005`, `HAZ-007` | Submit `../../outside.dcm`, escaping symlinks, `s3://` URIs, disallowed remote hosts (`ALLOWED_REMOTE_HOSTS`), disabled remote URIs (`ALLOW_REMOTE_URIS=False`), requests exceeding `MAX_FILES_PER_REQUEST`, and streams exceeding `MAX_UPLOAD_MB`. Verify deterministic rejections / per-item `FAILED` containment. | `tests/unit/test_path_sandbox.py`, `tests/unit/test_ingest_service.py`, `tests/unit/test_api_validate.py` *(Implemented)* |
| **TC-SEC-003** | Unit | PS3.15 PHI CSV Redaction / `REQ-SEC-003`, `HAZ-004` | Validate dataset containing `PatientName`, `PatientID`, and PS3.15-flagged elements with `REDACT_PHI=True`. Verify VR/VM errors are still caught while `element_csv` writes `"[REDACTED]"` and `phi_redacted=true`. | `tests/unit/test_phi.py`, `tests/unit/test_iod_and_element_service.py`, `tests/unit/test_report_and_compliance.py` *(Implemented)* |
| **TC-SEC-004** | Unit | Zero-PHI Structured Logging & URL Secret Scrubbing / `REQ-SEC-004`, `HAZ-004` | Run ingest/validation and failure paths on synthetic patient identifiers and presigned URLs (`https://user:pass@host/a.dcm?sig=SECRET`), then assert zero occurrences of raw PHI or URL secrets in logs or `source_label`. | `tests/unit/test_logging.py`, `tests/unit/test_ingest_service.py` *(Implemented)* |
| **TC-SEC-005** | Unit | Reverse-Proxy Scope & `SecretStr` Hygiene / `REQ-SEC-005`, `HAZ-006`, `HAZ-009` | Verify `GOSMART_DCK_DICTIONARY_API_KEY` (`gs_dict_secret123`) injects outbound headers while `repr(settings)`, `settings.model_dump()`, and logs mask the secret. | `tests/unit/test_config.py`, `tests/unit/test_service_scaffolds.py` *(Implemented)* |
| **TC-SEC-006** | Unit | Non-Clinical, Non-Public & Apache-2.0 Disclaimers / `REQ-SEC-006`, `HAZ-006` | Inspect FastAPI OpenAPI `/openapi.json` description, startup disclaimer banner, and resident `LICENSE` file. Verify presence of non-clinical development-tool notice, non-public endpoint notice, LiteSpeed/Nginx proxy note, PHI warning, and Apache-2.0 license text. | `tests/unit/test_service_scaffolds.py`, `tests/unit/test_api_validate.py` *(Implemented)* |
| **TC-SEC-007** | Unit | Read-Only Source File Preservation / `REQ-SEC-007`, `HAZ-010` | Compute SHA-256 digest of read-only (`0o444`) source DICOM files before and after sandbox validation and ingestion. Verify identical SHA-256 and zero write attempts. | `tests/unit/test_path_sandbox.py` *(Implemented)* |

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
