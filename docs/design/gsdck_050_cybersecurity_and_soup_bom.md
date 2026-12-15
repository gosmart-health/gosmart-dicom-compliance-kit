# Cybersecurity & Software of Unknown Provenance (SOUP) BOM

**Document ID:** CYB-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Standard Alignment:** FDA Cybersecurity in Medical Devices Guidance, IEC 81001-5-1, IEC 62304 Clause 8.1.2  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Cybersecurity Scope & Threat Model

### 1.1 Intended Deployment Boundary & Perimeter Assumptions

`gosmart-dck` is an open-source (**Apache-2.0**) **development and engineering QA verification tool** that is **not intended for clinical production use** and **not intended to be serviced on a public network endpoint** (`REQ-SEC-001`, `REQ-SEC-006`).

- **Loopback Default:** Standalone service execution binds to `127.0.0.1:8082` by default.
- **External Reverse-Proxy Delegation (Out of Scope):** `gosmart-dck` intentionally omits built-in inbound HTTP authentication, authorization, TLS termination, and WAF/rate-limiting controls. Whenever an operator exposes `gosmart-dck` across an internal development network, perimeter security **must** be provided externally via a reverse web proxy such as **LiteSpeed** or **Nginx** (`REQ-SEC-005`; see [`gsdck_060_authentication_authorization.md`](./gsdck_060_authentication_authorization.md)). Note that while the software warns against public or unproxied network exposure, the developer cannot technically enforce downstream operator network configurations.

### 1.2 STRIDE Threat Summary

| STRIDE Category | Threat Scenario in `gosmart-dck` | Architectural / Operational Control |
| :--- | :--- | :--- |
| **Spoofing** | Unauthenticated remote caller invokes `/api/v1/validate` on a network-exposed port; or leaked Dictionary API key. | Default `127.0.0.1` loopback binding (`REQ-SEC-001`); external **LiteSpeed / Nginx** reverse proxy required for internal network AuthN/TLS (`REQ-SEC-005`); outbound `GOSMART_DCK_DICTIONARY_API_KEY` wrapped in `SecretStr`. |
| **Tampering** | Validation run modifies source DICOM files on disk, or concurrent threads mutate shared dataset/result records. | Read-only source file access (`REQ-SEC-007`); immutable `TrackedValidationResource` snapshots managed under `RLock` in `StorageManager` (`REQ-FUN-012`, `REQ-FUN-014`). |
| **Repudiation** | Lack of operational correlation across concurrent validation requests and runs. | `structlog` UTC ISO-8601 JSONL logging with `contextvars` (`request_id`, `run_id`) and 7-day auto-rotation (`REQ-FUN-015`, `REQ-FUN-016`). |
| **Information Disclosure** | PHI leaked in inline `element_csv` strings or application logs; arbitrary local file read via URI traversal; URL query token leakage. | Default PS3.15 `[REDACTED]` masking (`REQ-SEC-003`), inline CSV delivery with zero host path exposure (`REQ-FUN-012`), `StorageManager` TTL auto-purge (`REQ-FUN-014`), URL credential/query scrubbing, strict zero-PHI logging (`REQ-SEC-004`), and `GOSMART_DCK_ALLOWED_INPUT_DIRS` path/symlink sandboxing (`REQ-SEC-002`). |
| **Denial of Service** | Giant upload/remote stream, multi-slice RAM exhaustion, or malformed compressed pixel stream crashing Uvicorn. | Streaming `GOSMART_DCK_MAX_UPLOAD_MB=512` and `GOSMART_DCK_MAX_FILES_PER_REQUEST=64` ceilings (`REQ-SEC-002`), `StorageManager` item/memory eviction (`REQ-FUN-014`), per-instance pixel buffer release (`REQ-PERF-003`), `< 1.0 ms` NumPy gate (`REQ-PERF-001`), and best-effort fault containment (`REQ-PERF-004`). |
| **Elevation of Privilege** | Malicious DICOM header/pixel payload attempting code execution or arbitrary filesystem escape. | Pure-Python/bounds-checked NumPy parsing with pinned decoder wheels, no shell execution, and canonical root-directory sandboxing (`REQ-SEC-002`). |

---

## 2. SOUP / Software Bill of Materials (SBOM)

`gosmart-dck` itself is distributed under the **Apache License, Version 2.0** ([`LICENSE`](../../LICENSE)). All third-party Software of Unknown Provenance (SOUP) runtime dependencies are permissive open-source packages managed deterministically via `pyproject.toml` and `uv.lock`:

| Component | Version Spec | License | Status | Purpose | Known Anomalies / Risk Control |
| :--- | :--- | :--- | :---: | :--- | :--- |
| **`python`** | `>=3.14` | PSF-2.0 | Locked | Core runtime interpreter | Use patched Python 3.14+ builds; CI tests enforce compatibility. |
| **`fastapi`** | `>=0.165.2` | MIT | Locked (`pyproject.toml`) | REST API framework & OpenAPI 3.x schema generation | Enforce Pydantic v2 request validation and upload size ceilings (`REQ-SEC-002`). |
| **`gosmart-models`** | Git (`https://github.com/gosmart-health/gosmart-models`, `main`, `subdirectory="python"`) | Apache-2.0 (first-party) | Locked (`pyproject.toml` / `uv.lock`) | Shared GoSmart Dictionary Service REST contract models (`models.dictionary`) | First-party repository installed directly from GitHub `main` (`subdirectory="python"`); immutable `GoSmartModel` schemas (`REQ-INT-003`). |
| **`pydantic`** | `>=2.14.4` | MIT | Locked (`pyproject.toml`) | Domain DTO validation & `SecretStr` credential masking | Strict schema validation across SDK and REST boundaries (`REQ-FUN-017`). |
| **`pydantic-settings`** | `>=2.16.3` | MIT | Locked (`pyproject.toml`) | `GOSMART_DCK_*` environment & `.env` configuration loader | Validated startup settings (`REQ-FUN-017`). |
| **`uvicorn[standard]`** | `>=0.55.0` | BSD-3-Clause | Locked (`pyproject.toml`) | ASGI HTTP server with standard performance extras | Bind to `127.0.0.1` by default; front with **LiteSpeed** or **Nginx** when proxied internally (`REQ-SEC-001`, `REQ-SEC-005`). |
| **`python-multipart`** | `>=0.0.33` | Apache-2.0 | Locked (`pyproject.toml`) | Multipart DICOM file stream upload parsing in FastAPI | Enforce `GOSMART_DCK_MAX_UPLOAD_MB` ceiling prior to full buffering (`REQ-SEC-002`). |
| **`httpx`** | `>=0.28.1` | BSD-3-Clause | Locked (`pyproject.toml`) | Outbound REST client for GoSmart Dictionary Service & remote DICOM URI fetch | Configure explicit timeouts, streaming byte ceilings, and bounded retries (`REQ-INT-003`, `REQ-SEC-002`). |
| **`pykka`** | `>=4.5.0` | Apache-2.0 | Locked (`pyproject.toml`) | Actor-based concurrency coordination (`gosmart_dck.actor`) | Isolate actor lifecycles and supervise batch validation tasks without mutating shared global state (`REQ-PERF-003`). |
| **`pydicom`** | `>=3.0.2` | MIT | Locked (`pyproject.toml`) | DICOM Part-10 header, sequence, and pixel dataset parsing | Open files read-only; trap malformed tag/EOF exceptions (`REQ-PERF-004`, `REQ-SEC-007`). |
| **`numpy`** | `>=2.5.5` | BSD-3-Clause | Locked (`pyproject.toml`) | Vectorized `ImageQualityGate` signal & FFT computation | Release per-frame arrays post-evaluation to cap memory (`REQ-PERF-003`). |
| **`structlog`** | `>=26.1.0` | MIT / Apache-2.0 | Locked (`pyproject.toml`) | Structured JSONL & console logging with `contextvars` | Enforce zero-PHI processor/call-site discipline and 7-day `TimedRotatingFileHandler` (`REQ-FUN-015`, `REQ-FUN-016`, `REQ-SEC-004`). |
| **`typer`** | `>=0.29.1` | MIT | Locked (`pyproject.toml`) | Command-line interface framework (`gosmart_dck.cli`) | Strict CLI argument validation and read-only source file handling. |
| **`rich`** | `>=15.0.0` | MIT | Locked (`pyproject.toml`) | Formatted terminal rendering for CLI and dev console logs | Ensure console output respects `REDACT_PHI` and zero-PHI logging rules (`REQ-SEC-003`, `REQ-SEC-004`). |
| **`pillow`** | `>=13.0.0` | MIT-CMU | Locked (`pyproject.toml`) | Image codec plugin for JPEG Baseline/Extended and JPEG 2000 fallback decompression | Isolate decompression inside try/except fault boundaries (`REQ-FUN-008`, `REQ-PERF-004`). |
| **`pylibjpeg`** | `>=2.1.0` | MIT | Locked (`pyproject.toml`) | `pydicom` compressed pixel data plugin dispatcher | Pure-Python dispatcher routing compressed frames to native permissive plugins (`REQ-FUN-008`). |
| **`pylibjpeg-openjpeg`** | `>=2.6.0` | MIT (OpenJPEG/OpenJPH BSD-2-Clause) | Locked (`pyproject.toml`) | Native JPEG 2000 (`.90`/`.91`) and High-Throughput JPEG 2000 / HTJ2K (`.201`/`.202`/`.203`) decompression | Isolate decompression inside try/except fault boundaries (`REQ-FUN-008`, `REQ-PERF-004`). |
| **`pylibjpeg-rle`** | `>=2.2.0` | MIT | Locked (`pyproject.toml`) | Native RLE Lossless (`1.2.840.10008.1.2.5`) decompression | Isolate decompression inside try/except fault boundaries (`REQ-FUN-008`, `REQ-PERF-004`). |
| **`python-gdcm`** | `>=3.2.6` | Apache-2.0 (GDCM BSD-3-Clause) | Locked (`pyproject.toml`) | Native permissive decompression of JPEG Baseline/Extended/Lossless/SV1 (`.50`/`.51`/`.57`/`.70`), JPEG-LS (`.80`/`.81`), and JPEG 2000 (`.90`/`.91`) without GPLv3 codecs | Isolate decompression inside try/except fault boundaries (`REQ-FUN-008`, `REQ-PERF-004`). |

*(Development-only tools `pytest>=9.2.0`, `ruff>=0.17.5`, `pyrefly>=0.60.0`, `cyclonedx-bom>=8.0.1`, `pip-audit>=2.7.0`, and `zensical>=0.1.3` are isolated in `dev`/`docs` dependency groups and excluded from runtime wheel artifacts and runtime CycloneDX SBOMs.)*

---

## 3. PHI Protection & Vulnerability Management

### 3.1 PHI Safeguards in Development & QA Environments
1. **Default PS3.15 CSV Redaction (`REQ-SEC-003`):** `GOSMART_DCK_REDACT_PHI=True` replaces identifying and PS3.15 Basic Confidentiality Profile tag values with `"[REDACTED]"` in inline `element_csv` streams.
2. **Zero-PHI 7-Day Rotating Logs (`REQ-SEC-004`, `REQ-FUN-016`):** Application logs record only operational correlation IDs, SOP Class UIDs, frame metrics, and error codes, auto-rotating weekly (`LOG_ROTATION_DAYS=7`, `LOG_BACKUP_COUNT=8`).
3. **Ephemeral `StorageManager` Retention (`REQ-FUN-014`):** Tracked in-memory datasets and inline CSV streams expire automatically after `GOSMART_DCK_STORAGE_TTL_SEC` (`1` hour default), evict under `STORAGE_MAX_ITEMS` / `STORAGE_MAX_MEMORY_MB` bounds, or purge immediately via `DELETE /api/v1/validate/{run_id}` without exposing local files to clients.

### 3.2 Deterministic Dependency Locking, Automated CycloneDX SBOM & CVE Governance
- **Lockfile Integrity:** All direct and transitive dependencies are pinned with cryptographic hashes in [`uv.lock`](../../uv.lock) and installed reproducibly via `uv sync --locked` (verified in CI with `uv lock --check`).
- **Automated CI/CD CycloneDX SBOM:** Every CI run in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) provisions an isolated runtime-only virtual environment (`uv sync --locked --no-dev`), generates a schema-validated CycloneDX JSON SBOM via `cyclonedx-py environment --pyproject pyproject.toml --output-format JSON -o sbom-cyclonedx.json`, and publishes `sbom-cyclonedx.json` as a build artifact.
- **Vulnerability Monitoring:** CI runs `pip-audit` against frozen runtime requirements exported from `uv.lock`, supplemented by GitHub Dependabot / Security Advisories; critical or high CVEs affecting runtime dependencies trigger lockfile upgrades and full unit regression verification before release.

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
