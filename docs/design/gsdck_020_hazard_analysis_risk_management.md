# Hazard Analysis & Software Risk Management Plan

**Document ID:** RMF-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Standard Alignment:** ISO 14971:2019, IEC 62304 Clause 7, FDA SaMD Safety Guidance (Applied as Engineering Best Practice)  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Risk Management Framework

### 1.1 Scope & Non-Clinical Development Context

This document establishes the software hazard analysis and risk management controls for **`gosmart-dicom-compliance-kit` (`gosmart-dck`)**.

- **Development Tool Only:** `gosmart-dck` is strictly a **software development, interoperability testing, and engineering QA verification tool**. It is **not intended for clinical production use**, clinical diagnostic viewing, or patient care decisions (`REQ-SEC-006`).
- **Non-Public Endpoint & Reverse-Proxy Assumption:** `gosmart-dck` is **not intended to be serviced on a public network endpoint**, and inbound REST API authentication, authorization, and TLS are **outside of project scope** (expected to be provided via **LiteSpeed** or **Nginx** if deployed on an internal network). Because the developer cannot technically prevent downstream operators from misdeploying the open-source software, `gosmart-dck` is distributed under the [Apache License, Version 2.0](../../LICENSE) on an **"AS IS" BASIS**, supplemented by defensive defaults (`127.0.0.1` binding, PS3.15 PHI redaction, and explicit operational warnings).

### 1.2 Severity, Probability & Acceptability Scales

Even as a non-clinical **IEC 62304 Class A** development tool, ISO 14971 engineering discipline is applied to mitigate indirect quality hazards (false compliance reporting), data privacy hazards (PHI leakage during QA testing), and host integrity hazards:

- **Severity Levels:**
  - **Low (`S1`):** Minor diagnostic inconvenience or cosmetic reporting defect during developer testing.
  - **Moderate (`S2`):** Service unavailability, test workflow disruption, or ambiguous QA output requiring re-run.
  - **Serious (`S3`):** Silent false-pass of corrupted DICOM data in an engineering test gate, accidental overwrite of local test datasets, or unintended local PHI disclosure in reports/logs.
- **Probability of Occurrence (Software Failure / Misuse Likelihood):**
  - **Improbable (`P1`)**, **Remote (`P2`)**, **Occasional (`P3`)**, **Frequent (`P4`)**.
- **Risk Estimation:** `Acceptable` (`Low`), `ALARP / Mitigate` (`Medium`), `Unacceptable without Control` (`High`). All identified `Medium` and `High` initial risks require software design controls verified in [`gsdck_030_verification_and_validation_plan.md`](./gsdck_030_verification_and_validation_plan.md).

---

## 2. Hazard Analysis Matrix

| Hazard ID | Hazard Description | Cause / Trigger | Severity | Initial Risk | Software Risk Mitigation (Design Control) | Residual Risk | Verification Method |
| :--- | :--- | :--- | :---: | :---: | :--- | :---: | :--- |
| **HAZ-001** | False-negative compliance `PASS` on structurally invalid Part-10 files or datasets missing mandatory CIOD Modules, Macros, or Type `1`/`2` Data Elements. | Incomplete header/delimiter checks, missing recursive `SQ` traversal, or unvalidated VR/VM/`PN`/CID rules. | Serious (`S3`) | High | Enforce strict 4-stage deterministic validation across Part-10 framing (`REQ-FUN-001`), CIOD Modules (`REQ-FUN-002`), Functional Group & Attribute Macros (`REQ-FUN-003`), recursive Type `1`/`2`/`3` presence & logical `SQ` completeness (`REQ-FUN-005`), VR/VM/`PN`/length/charset (`REQ-FUN-006`), and Enumerated/CID/Private-Creator rules (`REQ-FUN-007`), verified against controlled defect-injected MR failure fixtures (`REQ-FUN-018`). | Low (`Acceptable`) | Unit & harness tests `TC-P10-001`–`002`, `TC-IOD-001`–`002`, `TC-ELM-001`–`004`, `TC-GEN-001` |
| **HAZ-002** | False compliance claim or silent skip on Conditional (`C`) Modules/Macros or Type `1C`/`2C` Data Elements whose conditions exist only as free-text prose. | Naive heuristic parsing or defaulting prose conditions to `NOT_MET`. | Moderate (`S2`) | Medium | Evaluate only machine-readable structured predicates deterministically; explicitly classify all prose-only conditional items as `CONDITIONAL_UNVERIFIED` (`MANUAL_REVIEW`) with normative condition prose preserved in CSV outputs (`REQ-FUN-004`). | Low (`Acceptable`) | Unit test `TC-IOD-003` |
| **HAZ-003** | Corrupted image frames (row-stride horizontal sync shearing, raw-decoded compressed static, saturated/blank buffers, or YBR/RGB color inversions) pass QA unnoticed, or benign edge air slices trigger false series rejection. | Validating DICOM header tags without decoding bitstreams, inspecting pixel spatial/channel statistics, or considering series slice position. | Serious (`S3`) | High | Decode Transfer Syntaxes (`REQ-FUN-008`), run deterministic NumPy `ImageQualityGate` for rail, `WHITE_NOISE`, FFT `HORIZONTAL_SYNC_ERROR`, and 3-channel color defects including `RGB_BGR_SWAP_SUSPECT` (`REQ-FUN-009`, `REQ-FUN-010`), and apply `BOUNDARY_AIR_SLICE` series aggregation (`REQ-FUN-011`). | Low (`Acceptable`) | Unit tests `TC-PIX-001`–`005` |
| **HAZ-004** | Unintended disclosure of Protected Health Information (PHI) when developers inspect datasets containing real patient tags via inline CSV report streams, ephemeral storage, or rotating log files. | Emitting raw element values into `element_csv`, retaining ephemeral datasets/CSVs indefinitely, leaking URL tokens, or logging DICOM attribute contents in `structlog`/tracebacks. | Serious (`S3`) | High | Mask PS3.15 `DicomConfidentialityProfile` and identifying tags as `"[REDACTED]"` by default (`GOSMART_DCK_REDACT_PHI=True`, `REQ-SEC-003`), avoid exposing direct local file paths (`REQ-FUN-012`), auto-purge ephemeral datasets and CSV streams via `StorageManager` TTL (`REQ-FUN-014`), strip URI credentials/query secrets, and enforce strict zero-PHI structured logging (`REQ-SEC-004`, `REQ-FUN-015`, `REQ-FUN-016`). | Low (`Acceptable`) | Unit tests `TC-SEC-003`, `TC-SEC-004`, `TC-RPT-002`, `TC-LOG-001`–`002` |
| **HAZ-005** | Arbitrary local file read, directory traversal, or uncontrolled remote download via crafted `/api/v1/validate` URI payloads. | Accepting unvalidated relative paths (`../../etc/...`), symlinks escaping intended test directories, unsupported schemes (`s3://`, `gs://`), or unpolicy-checked remote URLs. | Serious (`S3`) | High | Canonicalize local `file://` and filesystem paths (`Path.resolve(strict=True)`), enforce `GOSMART_DCK_ALLOWED_INPUT_DIRS` root sandboxing without echoing host directory paths, and govern remote HTTP(S) downloads via `GOSMART_DCK_ALLOW_REMOTE_URIS`, optional `GOSMART_DCK_ALLOWED_REMOTE_HOSTS`, and `GOSMART_DCK_URI_FETCH_TIMEOUT_SEC` (`REQ-SEC-002`). | Low (`Acceptable`) | Unit & API tests `TC-SEC-002` |
| **HAZ-006** | Operator deploys `gosmart-dck` on a public internet endpoint or clinical production network without an authenticating reverse proxy (unauthenticated access or clinical misuse). | Rebinding `GOSMART_DCK_HOST` from `127.0.0.1` to `0.0.0.0` without fronting via LiteSpeed or Nginx, or using development QA reports as clinical production gates. | Serious (`S3`) | Medium | Bind to `127.0.0.1` by default (`REQ-SEC-001`), keep all processing strictly local, and emit prominent startup banners, `/docs` OpenAPI notices, and repository documentation stating non-clinical development-only use, non-public posture, mandatory **LiteSpeed/Nginx** reverse-proxy delegation, and Apache-2.0 `"AS IS"` operator responsibility (`REQ-SEC-005`, `REQ-SEC-006`). *(Note: Developer cannot technically prevent operator misdeployment.)* | Low (`Acceptable` w/ Warning) | Unit & API tests `TC-SEC-001`, `TC-SEC-005`, `TC-SEC-006` |
| **HAZ-007** | Host out-of-memory (OOM) exhaustion or FastAPI event-loop starvation during multi-slice batch submissions or oversized multipart/remote streams. | Retaining unbounded in-memory datasets/pixel volumes in RAM, running blocking parsing/downloads on the main async loop, or unbounded upload streams. | Moderate (`S2`) | Medium | Enforce streaming `GOSMART_DCK_MAX_UPLOAD_MB=512` and `GOSMART_DCK_MAX_FILES_PER_REQUEST=64` (`REQ-SEC-002`), enforce `StorageManager` `STORAGE_MAX_ITEMS` and `STORAGE_MAX_MEMORY_MB` eviction plus post-analysis `release_dataset()` (`REQ-FUN-014`), release decoded frame buffers per instance (`REQ-PERF-003`), keep frame gate `< 1.0 ms` (`REQ-PERF-001`), and run ingest off the main event loop (`REQ-FUN-013`). | Low (`Acceptable`) | Unit & Perf tests `TC-PRF-001`, `TC-PRF-003`, `TC-API-001`, `TC-RPT-002` |
| **HAZ-008** | Unhandled server crash or worker deadlock caused by fuzzing inputs, non-DICOM binaries, missing Part-10 preambles, malformed VR lengths, or corrupted JPEG/J2K/HTJ2K/RLE bitstreams. | Uncaught parser or native codec exceptions propagating out of request or batch workers. | Moderate (`S2`) | Medium | Enforce Pydantic v2 payload/settings schemas (`REQ-FUN-017`) and best-effort per-item/per-stage fault containment translating missing preambles into warnings and corrupt inputs/codecs into per-item `FAILED` / `DECODE_FAILURE` rows while continuing sibling items (`REQ-PERF-004`). | Low (`Acceptable`) | Unit tests `TC-PRF-004`, `TC-CFG-001`, `TC-API-001` |
| **HAZ-009** | Silent validation drift, false-pass under Dictionary outage, request hangs, or outbound API key leakage when communicating with the GoSmart Dictionary Service. | Unversioned caching, missing HTTP timeouts, degraded fallback when Dictionary Service is offline, or plain-text credential logging. | Moderate (`S2`) | Medium | Abstract behind `DictionaryClient` with `10.0`s timeout and bounded retries (`REQ-INT-003`), fail fast with explicit `DictionaryServiceError` (zero silent fallback) whenever Dictionary Service is unavailable, key `InMemoryDictionaryCache` by `dictionary_version` (`REQ-PERF-002`, `REQ-FUN-012`), and wrap `GOSMART_DCK_DICTIONARY_API_KEY` in `SecretStr` (`REQ-SEC-005`). | Low (`Acceptable`) | Unit tests `TC-DIC-001`–`003`, `TC-SEC-005` |
| **HAZ-010** | Accidental corruption of local source DICOM test datasets or disruption of host application logging when imported in-process inside GoSmart Graphite. | Opening source files in read/write mode or calling `root_logger.handlers.clear()` on Python package import. | Serious (`S3`) | Medium | Open source DICOM files strictly read-only (`REQ-SEC-007`) and keep SDK imports handler-neutral via `get_logger(__name__)`, invoking `setup_logging()` only in standalone service mode (`REQ-FUN-015`, `REQ-INT-001`). | Low (`Acceptable`) | Unit tests `TC-SEC-007`, `TC-SDK-001`, `TC-LOG-001` |

---

## 3. Risk Management Conclusion

All ten software hazards (`HAZ-001` through `HAZ-010`) identified for `gosmart-dck` are mitigated to `Acceptable` residual risk levels through deterministic validation design, default loopback isolation, local filesystem sandboxing, PS3.15 PHI redaction, zero-PHI rotating structured logs, and explicit operational disclosures regarding non-clinical development-only use and external reverse-proxy (**LiteSpeed** / **Nginx**) perimeter security. Under **IEC 62304 Class A** engineering controls and **Apache License 2.0** terms, the architecture is acceptable for development and engineering QA use.

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
