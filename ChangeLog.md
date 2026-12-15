# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> ### PRE-RELEASE PRODUCT - RAPID CHANGES + BREAKING CHANGES
>
> Please be aware that this product is still in active development with
> rapid development iterations and frequent breaking changes.

## [Unreleased]

## [0.2.0] - 2026-12-15

### Added

- **Docker & Multi-Arch Release Support (`docker/`):**
  - Added multi-stage `docker/Dockerfile`, `docker/docker-compose.yaml`, `docker/release.sh`, `docker/release.ps1`, and `docker/README.md` for non-root container builds and multi-architecture publishing (`#7`).
- **CLI Visibility & Diagnostic Prioritization (`src/gosmart_dck/cli/`):**
  - Added `--patient-name-policy` CLI override (`standard` vs. `strict`) and kept `info[PN_EXTENDED_CHECK_SKIPPED]` visible in non-verbose console output and `element.csv` `finding_detail` (`#38`).
  - Added aggregate frame gate breakdown (`G/S/B`) to the Rich summary panel and color-highlighted non-zero `S:` / `B:` cells in the per-file table (`#52`).
  - Added `bits=` and `photometric=` metadata plus polarity-aware help text for `MONOCHROME1` `ALL_BLACK` and `ALL_WHITE` diagnostics (`#47`, `#52`).
- **Expanded MR Failure Corpus Fixtures (`tests/harness/mr_failure_generator.py`):**
  - Split `MONOCHROME1` polarity verification into explicit `PIX-08a` (`4095` → `ALL_BLACK`) and `PIX-08b` (`0` → `ALL_WHITE`) fixtures with conflicting inherited `(2050,0020) PresentationLUTShape = 'IDENTITY'` removed (`#47`, `#52`).
  - Added JSON schema IDE mapping for generated failure fixture manifests.

### Changed

- **Stage 2 & Stage 3 Conditional, Emptiness, and Domain Validation (`src/gosmart_dck/service/`):**
  - Hardened Stage 2 Conditional (`C`) module evaluation so partially populated conditional modules missing required Type `1`/`2` elements fail Stage 2 (`#12`, `#51`).
  - Rejected whitespace-only string values on Type `1` / active Type `1C` elements (`EMPTY_TYPE_1_VALUE`), emitted `CONDITIONAL_TYPE_1C_EMPTY` warnings for empty Type `1C` elements under unverified prose conditions, recorded explicit zero-length `PASS` finding details for Type `2` elements, and included met conditional statement text in failing Type `1C`/`2C` `finding_detail` (`#12`–`#17`, `#51`, `#52`).
  - Added conservative PS3.3 Enumerated Values / Defined Terms fallback extraction from module-level `ElementRequirementSpec.description` with integer/hex normalization and zero-PHI `[REDACTED]` masking in `finding_detail` (`#38`, `#50`).
- **Stage 4 Pixel Gate & Series Boundary Aggregation (`src/gosmart_dck/service/pixel_gate_service.py`):**
  - Made `ImageQualityGateService` `msb_entropy` calculation bit-depth-aware (top 8 stored bits for `1 <= BitsStored < 16` when pixel values fit within `BitsStored`, falling back to upper byte `>> 8` for 16-bit or overflowed/byte-swapped streams) and updated `PIX-05` to viewer-compatible 12-bit MR encoding with full-range `WindowCenter`/`WindowWidth` (`#44`, `#52`).
  - Preserved underlying `ALL_BLACK` / `UNIFORM_GRAY` defect codes and explicit context text when `SeriesBoundaryAggregatorService` downgrades leading/trailing edge air slices to `GateStatus.SUSPECT` (`BOUNDARY_AIR_SLICE;ALL_BLACK`, `REQ-FUN-011`), fixed contradictory `BOUNDARY_AIR_SLICE` static help text, and prioritized high-signal Stage 4 / Part-10 / IOD warnings ahead of bulk `STANDARD_ELEMENT_NOT_IN_IOD` warnings (`#48`, `#52`).
- **Packaging & Dependencies:**
  - Pinned `gosmart-models` source to GitHub `main` branch in `pyproject.toml` / `uv.lock` and stripped ANSI escape sequences in CLI `--help`/`--version` unit test assertions.
  - Updated project version to `0.2.0` across `pyproject.toml`, `gosmart_dck.__version__`, `uv.lock`, `docker/`, `docs/zensical/docs/index.md`, and regulatory design documents (`docs/design/`).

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
