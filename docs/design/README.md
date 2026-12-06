# Design Controls & Regulatory Documentation

This directory contains the regulatory-compliant Design Controls documentation suite for **GoSmart DICOM Compliance Kit (`gosmart-dck`)**, aligned with **FDA 21 CFR 820.30**, **IEC 62304:2006+A1:2015**, **ISO 14971:2019**, and **ISO 13485:2016 Clause 7.3**.

The design documents are prefixed with `gsdck_XXX` in logical order (from requirements to architecture, risk management, verification & validation, traceability, cybersecurity, and authentication/authorization).

---

## Document Walkthrough Index

| Document | Regulatory Standard | Description |
| :--- | :--- | :--- |
| **[gsdck_000_software_requirements_spec.md](./gsdck_000_software_requirements_spec.md)** | IEC 62304 Cl. 5.2 / FDA 21 CFR 820.30 | **Software Requirements Specification (SRS)**: Functional, performance, security, and interface requirements. |
| **[gsdck_010_system_design_specification.md](./gsdck_010_system_design_specification.md)** | IEC 62304 Cl. 5.3 & 5.4 / FDA 21 CFR 820.30 | **System Design Specification (SDS / Architecture)**: Subsystem decomposition, external REST API integration (GoSmart Dictionary Service), and component interfaces. |
| **[gsdck_020_hazard_analysis_risk_management.md](./gsdck_020_hazard_analysis_risk_management.md)** | ISO 14971:2019 / IEC 62304 Cl. 7 | **Hazard Analysis & Risk Management Plan**: Software Risk Matrix identifying clinical and technical hazards and software design mitigations. |
| **[gsdck_030_verification_and_validation_plan.md](./gsdck_030_verification_and_validation_plan.md)** | IEC 62304 Cl. 5.5 - 5.7 | **Verification & Validation Plan (VVP)**: Verification protocols across automated unit, integration, and compliance validation tests. |
| **[gsdck_040_traceability_matrix.md](./gsdck_040_traceability_matrix.md)** | FDA Design Controls | **Requirements Traceability Matrix (RTM)**: Bi-directional traceability mapping **Requirements (SRS) <-> System Architecture (SDS) <-> Hazards (ISO 14971) <-> Verification Tests (V&V)**. |
| **[gsdck_050_cybersecurity_and_soup_bom.md](./gsdck_050_cybersecurity_and_soup_bom.md)** | FDA Cybersecurity Guidance / IEC 81001-5-1 | **Cybersecurity & SOUP BOM**: Software Bill of Materials (SBOM) for SOUP components, threat modeling, PHI protection, and vulnerability management procedures. |
| **[gsdck_060_authentication_authorization.md](./gsdck_060_authentication_authorization.md)** | HIPAA § 164.312 / FDA Section 524B / IEC 62304 Cl. 5.3 | **Authentication, Authorization & Identity Security Design Specification**: AuthN/AuthZ and identity controls for APIs and service integrations. |
