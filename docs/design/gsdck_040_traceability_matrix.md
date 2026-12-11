# Requirements Traceability Matrix (RTM)

**Document ID:** RTM-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Standard Alignment:** FDA 21 CFR 820.30, IEC 62304 Clause 5.1.1 / 5.7  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Purpose

Bi-directional traceability linking all 33 normative Software Requirements ([`gsdck_000`](./gsdck_000_software_requirements_spec.md)), System Design & Security Specifications ([`gsdck_010`](./gsdck_010_system_design_specification.md), [`gsdck_050`](./gsdck_050_cybersecurity_and_soup_bom.md), [`gsdck_060`](./gsdck_060_authentication_authorization.md)), Software Hazards ([`gsdck_020`](./gsdck_020_hazard_analysis_risk_management.md)), and Verification & Validation Test Cases ([`gsdck_030`](./gsdck_030_verification_and_validation_plan.md)) for the non-clinical `gosmart-dck` development toolkit.

---

## 2. Traceability Matrix

| Requirement ID (SRS) | Requirement Title | Design Section (SDS / CYB / SEC) | Hazard ID (RMF) | Verification Case (VVP) | Status |
| :--- | :--- | :--- | :---: | :--- | :---: |
| **REQ-FUN-001** | DICOM Part-10 File Preamble & Framing Validation | `SDS §2.2, §4.2.1` | `HAZ-001` | `TC-P10-001`, `TC-P10-002` | Implemented |
| **REQ-FUN-002** | SOP Class & Composite IOD Module Conformance | `SDS §2.2, §4.2.2` | `HAZ-001` | `TC-IOD-001`, `TC-GEN-001` | Implemented (Fail-fast verified) |
| **REQ-FUN-003** | Functional Group & Nested Attribute Macro Conformance | `SDS §2.2, §4.2.2` | `HAZ-001` | `TC-IOD-002` | Implemented |
| **REQ-FUN-004** | Deterministic Conditionality & Unverified Prose Handling | `SDS §4.2.2` | `HAZ-002` | `TC-IOD-003`, `TC-GEN-001` | Implemented |
| **REQ-FUN-005** | Data Element Presence & Requirement Type Validation | `SDS §4.2.3` | `HAZ-001` | `TC-ELM-001`, `TC-GEN-001` | Implemented |
| **REQ-FUN-006** | Data Element VR, VM, Length, PatientName & Character Set Validation | `SDS §4.1.1, §4.2.3` | `HAZ-001` | `TC-ELM-002`, `TC-ELM-004`, `TC-GEN-001` | Implemented (`PN` policy verified) |
| **REQ-FUN-007** | Value Domain, Coded Terminology (`CID`) & Private Tag Validation | `SDS §4.2.3` | `HAZ-001` | `TC-ELM-003`, `TC-GEN-001` | Implemented |
| **REQ-FUN-008** | Transfer Syntax Pixel Decoding & Buffer Geometry Validation | `SDS §4.3.1`; `CYB §2` | `HAZ-003` | `TC-PIX-001`, `TC-GEN-001` | Implemented |
| **REQ-FUN-009** | Deterministic Grayscale & Structural Frame Integrity Gate | `SDS §4.3.2` | `HAZ-003` | `TC-PIX-002`, `TC-PIX-003`, `TC-GEN-001` | Implemented |
| **REQ-FUN-010** | Deterministic 3-Channel Color & YUV/RGB Defect Detection | `SDS §4.3.2` | `HAZ-003` | `TC-PIX-004` | Implemented |
| **REQ-FUN-011** | Series-Level Boundary Air-Slice Aggregation | `SDS §4.3.3` | `HAZ-003` | `TC-PIX-005`, `TC-GEN-001` | Implemented |
| **REQ-FUN-012** | Inline CSV Compliance Report Streams & Per-Item JSON Results | `SDS §2.3, §4.4`; `CYB §1.2` | `HAZ-004`, `HAZ-009` | `TC-RPT-001`, `TC-API-001` | Implemented |
| **REQ-FUN-013** | Unified Multi-Modal Ingest & Validation Execution | `SDS §2.3, §4.4` | `HAZ-007` | `TC-API-001`, `TC-API-002` | Implemented |
| **REQ-FUN-014** | Ephemeral `StorageManager` TTL, Capacity Eviction & Explicit Cleanup | `SDS §4.4`; `CYB §3.1` | `HAZ-004`, `HAZ-007` | `TC-RPT-002` | Implemented (`StorageManager`) |
| **REQ-FUN-015** | Industrial-Strength Structured Logging (`structlog`) | `SDS §4.1.3`; `CYB §1.2` | `HAZ-004`, `HAZ-010` | `TC-LOG-001` | Implemented (`core/logging.py`) |
| **REQ-FUN-016** | 7-Day Auto-Rotating Application File Logging | `SDS §4.1.3`; `CYB §3.1` | `HAZ-004` | `TC-LOG-002` | Implemented (`core/logging.py`) |
| **REQ-FUN-017** | Pydantic v2 Schema Validation & Standardized Configuration | `SDS §4.1.1`; `CYB §2` | `HAZ-008` | `TC-CFG-001` | Implemented (`PATIENT_NAME_POLICY` verified) |
| **REQ-FUN-018** | Controlled DICOM Failure Corpus Generator & QA Verification Harness | `SDS §4.5` | `HAZ-001`, `HAZ-003` | `TC-GEN-001` | Implemented (`tests/harness/`) |
| **REQ-INT-001** | Importable Python SDK Interface for GoSmart Graphite | `SDS §2.2, §2.3`; `SEC §2` | `HAZ-010` | `TC-SDK-001`, `TC-DIC-003` | Implemented |
| **REQ-INT-002** | FastAPI REST Service & Unified `/api/v1/validate` Router | `SDS §2.2, §2.3` | — | `TC-PKG-001`, `TC-API-001`, `TC-API-002`, `TC-DIC-003` | Implemented |
| **REQ-INT-003** | Mandatory GoSmart Dictionary Service REST Client Abstraction | `SDS §3.1, §3.2` | `HAZ-009` | `TC-DIC-001`, `TC-DIC-003` | Implemented (Fail-fast verified) |
| **REQ-INT-004** | Terminal Command-Line Interface (`gosmart-dck`) & Compiler-Style Diagnostics | `SDS §2.2, §2.3, §4.5` | `HAZ-004`, `HAZ-010` | `TC-CLI-001`, `TC-DIC-003` | Implemented (Compiler diagnostics + log verified) |
| **REQ-PERF-001** | Sub-Millisecond Deterministic Frame Inspection Throughput | `SDS §4.3.2` | `HAZ-007` | `TC-PRF-001` | Implemented |
| **REQ-PERF-002** | Version-Keyed In-Memory Dictionary Caching | `SDS §3.2` | `HAZ-009` | `TC-DIC-002` | Implemented |
| **REQ-PERF-003** | Non-Blocking Execution & Bounded Ephemeral Memory | `SDS §4.3.1, §4.4` | `HAZ-007` | `TC-PRF-003`, `TC-API-002` | Implemented |
| **REQ-PERF-004** | Malformed Input, Best-Effort Continuation & Fault Containment | `SDS §4.2, §4.3.1, §4.4`; `CYB §2` | `HAZ-008` | `TC-PRF-004` | Implemented |
| **REQ-SEC-001** | Ephemeral Local Processing & Loopback Default Binding | `SDS §1.1, §4.1.1`; `CYB §1.1`; `SEC §1.2` | `HAZ-006` | `TC-SEC-001` | Implemented |
| **REQ-SEC-002** | Local Path Sandboxing, Remote URI Policy & Streaming Size Ceilings | `SDS §4.4`; `CYB §1.2`; `SEC §2.1` | `HAZ-005`, `HAZ-007` | `TC-SEC-002` | Implemented (`PathSandboxService`, `DicomIngestService`) |
| **REQ-SEC-003** | Configurable PS3.15 PHI Redaction in CSV Outputs | `SDS §4.1.2`; `CYB §3.1` | `HAZ-004` | `TC-SEC-003` | Implemented |
| **REQ-SEC-004** | Strict Zero-PHI Application Logging | `SDS §4.1.3`; `CYB §3.1` | `HAZ-004` | `TC-SEC-004`, `TC-CLI-001` | Implemented |
| **REQ-SEC-005** | External Reverse-Proxy Boundary & Outbound Credential Hygiene | `SDS §1.1, §3.2`; `CYB §1.1`; `SEC §1.1, §3.1, §3.2` | `HAZ-006`, `HAZ-009` | `TC-SEC-005` | Implemented |
| **REQ-SEC-006** | Development-Only, Non-Public & Apache-2.0 Operational Disclaimers | `SDS §1.1, §2.2`; `CYB §1.1`; `SEC §1.1` | `HAZ-006` | `TC-SEC-006` | Implemented (`disclaimers.py`, `main.py`) |
| **REQ-SEC-007** | Read-Only Source Dataset Integrity Preservation | `SDS §4.2.1, §4.4`; `CYB §1.2`; `SEC §2.1` | `HAZ-010` | `TC-SEC-007`, `TC-GEN-001` | Implemented |

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
