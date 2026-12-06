# Design Controls & Regulatory Documentation

This directory contains the structured Design Controls engineering documentation suite for **GoSmart DICOM Compliance Kit (`gosmart-dck`)**, aligned with **FDA 21 CFR 820.30**, **IEC 62304:2006+A1:2015**, **ISO 14971:2019**, and **ISO 13485:2016 Clause 7.3** engineering discipline.

> [!IMPORTANT]
> **Development Tool Boundary & Reverse-Proxy Security Scope**
>
> - `gosmart-dck` is strictly a **software development and engineering QA verification tool** and is **not intended for clinical production use**.
> - It is **not intended to be serviced on a public network endpoint** (while the developer cannot technically enforce downstream operator network configurations).
> - Inbound REST API security (TLS, authentication, authorization, IP filtering, and rate limiting) is **outside of `gosmart-dck`'s scope** and is expected to be provided externally via a reverse web proxy such as **LiteSpeed** or **Nginx**.

The design documents are prefixed with `gsdck_XXX` in logical order (from requirements to architecture, risk management, verification & validation, traceability, cybersecurity, and authentication/authorization boundary design).

---

## Document Walkthrough Index

| Document | Regulatory Standard | Description |
| :--- | :--- | :--- |
| **[gsdck_000_software_requirements_spec.md](./gsdck_000_software_requirements_spec.md)** | IEC 62304 Cl. 5.2 / FDA 21 CFR 820.30 | **Software Requirements Specification (SRS)**: Functional, performance, security, and interface requirements. |
| **[gsdck_010_system_design_specification.md](./gsdck_010_system_design_specification.md)** | IEC 62304 Cl. 5.3 & 5.4 / FDA 21 CFR 820.30 | **System Design Specification (SDS / Architecture)**: Subsystem decomposition, external REST API integration (GoSmart Dictionary Service), and component interfaces. |
| **[gsdck_020_hazard_analysis_risk_management.md](./gsdck_020_hazard_analysis_risk_management.md)** | ISO 14971:2019 / IEC 62304 Cl. 7 | **Hazard Analysis & Risk Management Plan**: Software Risk Matrix identifying operational/technical hazards and software design mitigations. |
| **[gsdck_030_verification_and_validation_plan.md](./gsdck_030_verification_and_validation_plan.md)** | IEC 62304 Cl. 5.5 - 5.7 | **Verification & Validation Plan (VVP)**: Verification protocols across automated unit, API contract, and compliance validation tests. |
| **[gsdck_040_traceability_matrix.md](./gsdck_040_traceability_matrix.md)** | FDA Design Controls | **Requirements Traceability Matrix (RTM)**: Bi-directional traceability mapping **Requirements (SRS) <-> System Architecture (SDS) <-> Hazards (ISO 14971) <-> Verification Tests (V&V)**. |
| **[gsdck_050_cybersecurity_and_soup_bom.md](./gsdck_050_cybersecurity_and_soup_bom.md)** | FDA Cybersecurity Guidance / IEC 81001-5-1 | **Cybersecurity & SOUP BOM**: Software Bill of Materials (SBOM) for SOUP components, threat modeling, PHI protection, and vulnerability management procedures. |
| **[gsdck_060_authentication_authorization.md](./gsdck_060_authentication_authorization.md)** | HIPAA § 164.312 / FDA Section 524B / IEC 62304 Cl. 5.3 | **Authentication, Authorization & Identity Security Design Specification**: Reverse-proxy boundary (LiteSpeed / Nginx), Graphite host delegation, and outbound service credential controls. |

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Provided on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**.
