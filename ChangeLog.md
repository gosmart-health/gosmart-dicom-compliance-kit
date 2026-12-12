# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> ### PRE-RELEASE PRODUCT - RAPID CHANGES + BREAKING CHANGES
>
> Please be aware that this product is still in active development with
> rapid development iterations and frequent breaking changes.

## [Unreleased]

## [0.1.1] - 2026-12-11

### Added

- **Unified Validation REST API (`src/gosmart_dck/api/`, `src/gosmart_dck/main.py`):**
  - Implemented `GET /health`, `POST /api/v1/validate`, `GET /api/v1/validate/{run_id}`, and `DELETE /api/v1/validate/{run_id}` accepting `multipart/form-data` uploads, sandboxed local `file://` / filesystem paths, remote `http(s)://` URIs, or combined submissions in a single request.
  - Added `DicomIngestService`, `PathSandboxService`, and thread-safe ephemeral `StorageManager` with TTL/item/memory eviction, URL secret scrubbing, and inline RFC 4180 CSV report streams (`iod_csv`, `element_csv`, `pixel_csv`).
- **4-Stage DICOM Compliance Pipeline (`src/gosmart_dck/service/`):**
  - **Stage 1 (`Part10ValidatorService`):** Read-only 128-byte preamble / `"DICM"` prefix inspection, Group `0002` validation, Media Storage UID parity checks, and best-effort headerless dataset continuation.
  - **Stage 2 (`ConditionEvaluatorService`, `IodValidatorService`):** Composite IOD module, Functional Group Macro (`5200,9229`/`5200,9230`), and Attribute Macro checks with structured predicate evaluation (`MET`/`NOT_MET`) and `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) prose handling.
  - **Stage 3 (`ElementValidatorService`):** Recursive sequence (`SQ`) path traversal, Type `1`/`1C`/`2`/`2C`/`3` presence and emptiness checks, polymorphic VR/VM/lexical/charset validation, Enumerated Values and Defined Terms, CID Code Sequence membership, Private Creator block ownership, configurable `(0010,0010)` `PatientName` policy (`standard` vs. `strict`), and PS3.15 PHI redaction.
  - **Stage 4 (`PixelDecoderService`, `ImageQualityGateService`, `SeriesBoundaryAggregatorService`):** Multi-syntax decompression (`RLE`, `JPEG`, `JPEG-LS`, `JPEG 2000`, `HTJ2K`), sub-millisecond vectorized NumPy quality gates (`ALL_BLACK`, `ALL_WHITE`, `UNIFORM_GRAY`, `WHITE_NOISE`, `HORIZONTAL_SYNC_ERROR`, and 3-channel color checks), and series boundary air-slice downgrading (`BOUNDARY_AIR_SLICE`).
  - Added `HttpDictionaryClient` with `InMemoryDictionaryCache`, mandatory fail-fast `DictionaryServiceError` propagation, `ComplianceValidator` Python SDK, `CsvReportWriterService`, and Pykka `BatchJobService`.
- **Terminal CLI & Compiler-Style Diagnostics (`src/gosmart_dck/cli/`):**
  - Added `gosmart-dck` / `python -m gosmart_dck` CLI for single-file and recursive/non-recursive folder scans, deterministic exit codes (`0`/`1`/`2`), per-instance `{sop_uid}.{status}.{iod,element,pixel}.csv` exports, Rich summaries, and plain-text diagnostic logs (`gosmart_dck_diagnostics.log`).
  - Added zero-PHI compiler-style diagnostics with dedicated `reason:` lines and `UnmappedElementContext` classification for `STANDARD_ELEMENT_NOT_IN_IOD` (identifying active CIOD, defining modules from `ElementDictionaryEntry.defining_modules`, inactive Conditional `C` modules evaluating `NOT_MET`, and attribute/module retirement status while keeping `actual:` strictly `[REDACTED]`).
- **Verification Harness, Sample Fixtures & CI:**
  - Added deterministic MR failure corpus generator (`tests/harness/mr_failure_generator.py`), synthetic MR and CT test fixtures (`tests/assets/`), REST `.http` integration checks (`tests/rest-integrated/`), live integration suites (`tests/integration/`), demo helper scripts (`demo-scripts/`), and `tests/unit/` coverage across all stages and CLI/API surfaces.
  - Configured `.github/workflows/ci.yml` for `uv lock --check`, `ruff`, `pyrefly`, `pytest`, CycloneDX SBOM generation, and `pip-audit`.

### Changed

- Migrated shared Dictionary Service REST contract DTOs to peer `gosmart-models` (`models.dictionary`, including `DefiningModuleRef`) re-exported via `gosmart_dck.model`.
- Updated `pyproject.toml`, `gosmart_dck.__version__`, `README.md`, regulatory design documents (`docs/design/`), informal design notes (`docs/design-notes-informal/`), and Zensical documentation (`docs/zensical/`) for release `0.1.1`.

## [0.1.0] - 2026-12-06

### Added

- Initial project scaffold for **GoSmart DICOM Compliance Kit (`gosmart-dck`)**.
- Python `src/gosmart_dck` package layout with FastAPI application entry point and unit smoke tests.
- Regulatory Design Controls placeholder documentation suite (`gsdck_000`–`gsdck_060`) under `docs/design/`.
- Zensical documentation site scaffold under `docs/zensical/`.
- Project AI instructions (`AGENTS.md`) and skills (`.agents/skills/quality_check`, `skills/system/run-workflow`).
