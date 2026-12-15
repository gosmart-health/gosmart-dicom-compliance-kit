# DICOM Failure Generation & Verification Requirements

**Status:** Requirements Confirmed (Pre-Implementation Plan)  
**Target Repository:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**Source Assets (Read-Only):** [`tests/assets/sample-mr/`](../../tests/assets/sample-mr/) (`IM_0001.dcm`, `IM_0002.dcm`, `IM_0003.dcm`)

---

## 1. Goal & Scope

Create a **DICOM Failure Generator & Verification Harness** under `tests/` that derives controlled, defect-injected DICOM files from the sample MRI assets in `tests/assets/sample-mr/` and verifies that `gosmart-dck` accurately detects each failure condition across its 4-stage validation pipeline.

Beyond pass/fail detection, this effort drives a key user-experience objective: ensuring validation findings are surfaced as **compiler-style diagnostic messages** (printed to the CLI console and saved to a diagnostic log file) that clearly identify **where** the violation occurred, **what** is wrong, and **how** the tool recommends fixing it.

---

## 2. Core Operational & Design Requirements

### 2.1 Non-Mutation & Persistent Ephemeral Output
- **Read-Only Source Assets:** Files under `tests/assets/sample-mr/` SHALL NEVER be modified in place (per `REQ-SEC-007`).
- **Ephemeral Local Output Directory (Retained on Disk):** Modified DICOM fixtures SHALL be written to a dedicated local, gitignored ephemeral directory (e.g., `./tmp/dicom-failure-fixtures/` or a user-specified output path).
- **No Automatic Deletion:** Generated fixtures SHALL remain on disk after generation and test execution so engineers can inspect them directly with `dcmdump` / `pydicom` and manually pass them into the `gosmart-dck` CLI or REST API.
- **Self-Describing Naming:** Directory and/or file names SHALL clearly hint at the injected failure category and specific defect, for example:
  - `01_module_missing_frame_of_reference.dcm`
  - `02_module_missing_type1_scanning_sequence.dcm`
  - `03_module_empty_type1_modality.dcm`
  - `06_element_vr_mismatch_study_date_da_as_sh.dcm`
  - `08_element_vm_under_min_image_position_patient.dcm`
  - `09_element_vm_over_max_pixel_spacing.dcm`
  - `12_sequence_incomplete_referenced_study.dcm`
  - `15_pixel_all_white_monochrome2.dcm`
  - `16_pixel_all_black_monochrome2.dcm`
  - `17_pixel_uncompress_error_corrupt_jpeg.dcm`
- **Deterministic UIDs & Manifest:** Each generated single-instance fixture SHALL receive a fresh, deterministic `SOPInstanceUID` (and matching `MediaStorageSOPInstanceUID`, except when deliberately testing a UID mismatch) so batch runs never collide. A machine-readable `manifest.json` SHALL be written alongside the generated files describing each fixture's source image, injected mutation, and expected finding(s).

### 2.2 Mandatory GoSmart Dictionary Service (Fail-Fast Across `gosmart-dck`)
- **Required Runtime Dependency:** The **GoSmart Dictionary Service** is required for all runtime validation workflows (CLI, REST API, Python SDK, and failure verification harness). Users are expected to use the online GoSmart Dictionary Service or launch their own local instance configured via `GOSMART_DCK_DICTIONARY_BASE_URL`.
- **Runtime Error on Unavailability (Zero Fallback):** If the GoSmart Dictionary Service is unreachable, times out, or returns an unexpected service error, `gosmart-dck` SHALL fail fast with an explicit runtime error (`DictionaryServiceError` — non-zero CLI error exit / explicit API error response) and SHALL NOT fall back to a degraded/local-pydicom-only validation mode.
- *(Note: Stateless unit tests under `tests/unit/` continue to inject a mocked `DictionaryClient` at the interface boundary per `AGENTS.md`, while all live runtime and harness verification paths require an active Dictionary Service.)*

### 2.3 Configurable Patient Name (`PN`) Validation Policy
- **Behavior Environment Variable:** Define a `GOSMART_DCK_`-prefixed configuration setting (e.g., `GOSMART_DCK_PATIENT_NAME_POLICY`) in `Settings` controlling how `PatientName (0010,0010)` (and `PN` VR elements) are validated:
  - **Default — Standard PS3.5 Mode (`standard`):** Enforces normative DICOM PS3.5 `PN` syntax rules only (at most 3 `=`-separated component groups `Alphabetic=Ideographic=Phonetic`, at most 5 `^`-separated components `Family^Given^Middle^Prefix^Suffix` per group, and at most 64 characters per component group). Ideographic and phonetic groups remain optional per PS3.5.
  - **Discoverability Notice When Skipped:** Whenever running in default `standard` mode, the compiler-style diagnostic output SHALL emit an **informational (`info` / `note`) message** explicitly stating that the extended `PatientName` full-name / ideographic / phonetic check was skipped and indicating the environment variable to enable it — ensuring the feature does not go unused, missed, or unrealized.
  - **Strict Full-Name & Phonetic Mode (`strict`):** In addition to PS3.5 syntax rules, actively enforces full-name component structure (`Family^Given`) and Ideographic/Phonetic component group definitions, emitting structured diagnostics and actionable remediation hints when missing.
- **Dual-Mode Unit Test Coverage:** Unit tests SHALL explicitly test **both** configuration modes (`standard` — including assertion of the informational skip notice — and `strict` — including assertion of missing full-name/ideographic/phonetic findings), alongside PS3.5 structural violations.

### 2.4 Sequence Framing vs. Logical Completeness
- **Binary Delimiter Errors Out of Scope:** Low-level binary sequence framing errors (such as missing `FFFE,E0DD` Sequence Delimitation Items or `FFFE,E00D` Item Delimitation Items) are rare in modern DICOM toolkits; silent absorption by `pydicom` is acceptable and does not require Stage 1 binary delimiter rejection.
- **Logical Sequence Completeness In Scope:** "Incomplete sequence" verification focuses on **IOD/attribute-level completeness** inside `SQ` items (missing required Type 1/Type 2 child attributes, incomplete Code Sequence triplets, and empty sequences where at least one item is required).

### 2.5 Compiler-Style Actionable Diagnostics (CLI Console & Log File)
- Validation findings SHALL be rendered in a **compiler-error-style text/log format** that communicates:
  1. **Severity & Machine-Readable Code:** e.g., `error[VR_MISMATCH]`, `warning[STANDARD_ELEMENT_NOT_IN_IOD]`, `info[PN_EXTENDED_CHECK_SKIPPED]`
  2. **Exact Location:** file name, stage, module/macro name, and canonical tag/attribute path (or frame index for pixel defects)
  3. **What Is Wrong (or Skipped):** clear description of expected vs. actual state (strictly preserving `GOSMART_DCK_REDACT_PHI` / zero-PHI rules)
  4. **Recommended Fix (`help:`):** specific, actionable remediation guidance telling the user how to resolve the issue (or how to enable an optional check).
- **Dual CLI Delivery (Console + Log File):** Under the `gosmart-dck` CLI:
  - **Console Output:** Print the compiler-style diagnostic log messages directly to the terminal alongside the validation summary.
  - **Diagnostic Log File:** Persist the same compiler-style diagnostic output to a readable log file (available in the CLI output folder alongside the CSV reports and/or via configured log output) so users can review, archive, or share diagnostics offline.

Example diagnostic style:

```text
info[PN_EXTENDED_CHECK_SKIPPED]: Extended PatientName full-name/ideographic/phonetic check was skipped (policy=standard; PS3.5 syntax only)
  --> 02_module_missing_type1_scanning_sequence.dcm
   | stage: Stage 3 (Element) | tag: (0010,0010) PatientName
   = help: Set GOSMART_DCK_PATIENT_NAME_POLICY=strict to enforce Family^Given and Ideographic/Phonetic component groups.

error[MISSING_TYPE_1]: Required Type 1 attribute (0018,0020) ScanningSequence is absent
  --> 02_module_missing_type1_scanning_sequence.dcm
   | stage: Stage 3 (Element) | module: MR Image | path: 00180020
   | expected: Type 1 (CS, VM 1-n), non-empty value required
   | actual:   <missing>
   = help: Add (0018,0020) ScanningSequence with a valid DICOM CS value (e.g., 'SE', 'IR', 'GR', 'EP', or 'RM').

error[VM_MISMATCH]: Actual Value Multiplicity (2) does not meet normative VM '3'
  --> 08_element_vm_under_min_image_position_patient.dcm
   | stage: Stage 3 (Element) | module: Image Plane | path: 00200032 (ImagePositionPatient)
   | expected: VR=DS, VM=3
   | actual:   VR=DS, VM=2
   = help: Provide all 3 patient-coordinate spatial values (x\y\z in mm) for (0020,0032) ImagePositionPatient.

error[ALL_WHITE]: Decoded pixel frame is saturated all-white (>= 99.5% at high rail)
  --> 15_pixel_all_white_monochrome2.dcm
   | stage: Stage 4 (Pixel Gate) | frame: 0 | 480x480 MONOCHROME2 (12-bit stored)
   | actual:   high_rail_fraction=1.000 (rail=4095)
   = help: Check for detector saturation, 0xFF buffer fill, or inverted PhotometricInterpretation (MONOCHROME1 vs MONOCHROME2).
```

---

## 3. Baseline Source Asset Profile (`tests/assets/sample-mr/`)

Inspection of `IM_0001.dcm`–`IM_0003.dcm` establishes the baseline characteristics used to design clean, realistic mutations:

| Property | Value in `sample-mr` |
| :--- | :--- |
| **SOP Class UID** | `1.2.840.10008.5.1.4.1.1.4` (`MR Image Storage`) |
| **Transfer Syntax UID** | `1.2.840.10008.1.2.1` (Explicit VR Little Endian, uncompressed) |
| **Modality** | `MR` |
| **Pixel Geometry** | `480 × 480`, `SamplesPerPixel=1`, `BitsAllocated=16`, `BitsStored=12`, `HighBit=11`, `PixelRepresentation=0`, `MONOCHROME2` |
| **Character Set** | `ISO_IR 100` |
| **Slice Count** | 3 slices (`IM_0001.dcm`, `IM_0002.dcm`, `IM_0003.dcm`) |
| **Populated Standard Sequences** | `(0008,1110) ReferencedStudySequence`, `(0008,1111) ReferencedPerformedProcedureStepSequence`, `(0040,0275) RequestAttributesSequence` |
| **Empty Standard Sequences** | `(0008,1032) ProcedureCodeSequence`, `(0008,1140) ReferencedImageSequence`, `(0040,0260) PerformedProtocolCodeSequence`, `(0040,0321) FilmConsumptionSequence` |
| **Private Elements** | 236 Philips private tags (groups `2001`, `2005`, etc.) |
| **Known Baseline Quirks** | `PatientName` is `'*I 30 TX B Liver and MRCP'` (no `^`/`=` delimiters); top-level `(0008,0100)/(0008,0102)/(0008,0104)` tags exist outside a sequence. Verification assertions MUST match targeted findings/error codes rather than assuming zero baseline warnings. |

---

## 4. Failure Scenario Catalog

### 4.1 Core Required Scenarios (Explicitly Requested)

#### A. Module & IOD Level (Stages 2 & 3)
| ID | Scenario | Mutation Strategy (Default MR Target) | Expected Detection |
| :--- | :--- | :--- | :--- |
| **MOD-01** | **Missing whole mandatory module** | Remove all tags of **Frame of Reference** (`(0020,0052) FrameOfReferenceUID`, `(0020,1040) PositionReferenceIndicator`) or **Image Plane** (`PixelSpacing`, `ImageOrientationPatient`, `ImagePositionPatient`, `SliceThickness`, `SliceLocation`). | Stage 2 `IodAssessment`: `FAIL` (`present=False`); Stage 3 `MISSING_TYPE_1` / `MISSING_TYPE_2` for module's required tags. |
| **MOD-02** | **Missing required element (Type 1 absent)** | Delete a Type 1 element from a mandatory module, e.g., `(0018,0020) ScanningSequence` (MR Image) or `(0020,000D) StudyInstanceUID` (General Study). | Stage 2 `FAIL` on module; Stage 3 `FAIL` (`MISSING_TYPE_1`). |
| **MOD-03** | **Empty required element (Type 1 zero-length)** | Keep a Type 1 tag present but set its value to `""`, e.g., `(0018,0020) ScanningSequence = ""` or `(0008,0060) Modality = ""`. | Stage 3 `FAIL` (`EMPTY_TYPE_1_VALUE`). |
| **MOD-04** | **Missing conditionally required module / element when condition is MET** | Satisfy a structured condition in the MR Image Storage CIOD from the GoSmart Dictionary Service and remove the required Conditional (`C`) module or Type `2C` element. | Stage 2/3 `FAIL` with `condition_eval=MET` (`MISSING_TYPE_2C` or conditional module missing). |
| **MOD-05** | **Violation of Type 1C elements (absent & empty when MET)** | Satisfy a Type `1C` structured condition and generate two cases: (a) delete the `1C` element (`MISSING_TYPE_1C`), and (b) leave the `1C` element present with zero-length (`EMPTY_TYPE_1_VALUE`). Include a control case where condition is `NOT_MET` (`PASS`). | Stage 3 `FAIL` (`MISSING_TYPE_1C` / `EMPTY_TYPE_1_VALUE`) when `MET`; no failure when `NOT_MET`. |
| **MOD-06** | **Violation of Type 2 (missing) elements** | Delete a Type 2 element, e.g., `(0008,0020) StudyDate` or `(0010,0010) PatientName`. Include a control case where a Type 2 tag is present with empty value `""` (`PASS`). | Stage 3 `FAIL` (`MISSING_TYPE_2`) when deleted; `PASS` when present and empty. |

#### B. Data Element Level (Stage 3)
| ID | Scenario | Mutation Strategy (Default MR Target) | Expected Detection |
| :--- | :--- | :--- | :--- |
| **ELM-01** | **VR mismatch** | Rewrite an Explicit VR tag with a non-normative VR (e.g., `(0008,0020) StudyDate` from `DA` → `SH`, or `(0018,0050) SliceThickness` from `DS` → `LO`). Optionally include a polymorphic VR violation (`US` vs. `SS` disagreeing with `PixelRepresentation`). | Stage 3 `FAIL` (`VR_MISMATCH`). |
| **ELM-02** | **VM mismatch — below minimum** | Provide fewer values than required, e.g., `(0020,0032) ImagePositionPatient` (VM `3`) with 2 values, or `(0028,0030) PixelSpacing` (VM `2`) with 1 value. | Stage 3 `FAIL` (`VM_MISMATCH`). |
| **ELM-03** | **VM mismatch — exceeding maximum** | Provide more values than allowed, e.g., `(0008,0060) Modality` (VM `1`) with `['MR', 'CT']`, or `(0028,0030) PixelSpacing` (VM `2`) with 3 values. | Stage 3 `FAIL` (`VM_MISMATCH`). |
| **ELM-04** | **PatientName missing phonetic / ideographic / full-name definitions** | Generate variants of `(0010,0010) PatientName`: <br>(a) Single token without `^` full-name components (e.g., `YAMADA`)<br>(b) `Alphabetic` full name only without ideographic/phonetic groups (`Yamada^Taro`)<br>(c) `Alphabetic=Ideographic` missing phonetic group (`Yamada^Taro=山田^太郎`)<br>(d) PS3.5 structural violations (`>3` `=` groups, `>5` `^` components, `>64` chars in a single group). | Evaluated according to the configurable `PN` policy env var: structural PS3.5 errors always `FAIL`; missing full-name/ideographic/phonetic groups flagged per configured policy with clear remediation guidance. |

#### C. Sequence Level (Stage 3 — Logical Completeness)
| ID | Scenario | Mutation Strategy (Default MR Target) | Expected Detection |
| :--- | :--- | :--- | :--- |
| **SEQ-01** | **Incomplete sequence item (missing required child element)** | Remove a required child element inside an existing sequence item, e.g., delete `(0008,1155) ReferencedSOPInstanceUID` from `(0008,1110) ReferencedStudySequence[0]`. | Stage 3 `FAIL` (`MISSING_TYPE_1` at canonical path `00081110[0]:00081155`). |
| **SEQ-02** | **Incomplete Code Sequence item** | Populate `(0008,1032) ProcedureCodeSequence` with an item containing `(0008,0100) CodeValue` but missing `(0008,0102) CodingSchemeDesignator` and/or `(0008,0104) CodeMeaning`. | Stage 3 `FAIL` (`MISSING_TYPE_1` / `INCOMPLETE_CODE_SEQUENCE_ITEM`). |
| **SEQ-03** | **Empty required sequence** | Set a Type 1 sequence (or a sequence whose item is required once populated) to 0 items where ≥ 1 item is expected. | Stage 3 `FAIL` (`EMPTY_TYPE_1_VALUE` / sequence emptiness finding). |

#### D. Pixel & Frame Quality Level (Stage 4)
| ID | Scenario | Mutation Strategy (Default MR Target) | Expected Detection |
| :--- | :--- | :--- | :--- |
| **PIX-01** | **All white** | Replace pixel array with uniform high-rail intensity (`4095` for 12-bit stored `MONOCHROME2`). | Stage 4 `GateStatus.BAD`, `DefectCode.ALL_WHITE`. |
| **PIX-02** | **All black** | Replace pixel array with uniform low-rail intensity (`0` for `MONOCHROME2`). | Stage 4 `GateStatus.BAD`, `DefectCode.ALL_BLACK`. |
| **PIX-03** | **Uncompress / decompression error** | Set `TransferSyntaxUID` to an encapsulated compressed syntax (e.g., JPEG Baseline `1.2.840.10008.1.2.4.50` or JPEG 2000 Lossless `1.2.840.10008.1.2.4.90`) and store corrupted/truncated encapsulated pixel fragments. | Stage 4 `DecodeStatus.ERROR`, `GateStatus.BAD`, `DefectCode.DECODE_FAILURE`. |

---

### 4.2 Extended Scenarios (In Scope — Comprehensive Coverage of `gosmart-dck`)

All extended scenarios below are **in scope** for thorough generation and verification across Stages 1–4 wherever cleanly and deterministically testable:

| Category | ID | Scenario | Expected Detection |
| :--- | :--- | :--- | :--- |
| **Stage 1: Part-10** | **P10-01** | Missing 128-byte preamble & `"DICM"` magic (headerless DICOM) | `MISSING_PART10_PREAMBLE` (`WARN`); Stages 2–4 still complete. |
| **Stage 1: Part-10** | **P10-02** | `MediaStorageSOPClassUID` / `MediaStorageSOPInstanceUID` mismatch with dataset UIDs | `MEDIA_STORAGE_SOP_CLASS_MISMATCH` / `MEDIA_STORAGE_SOP_INSTANCE_MISMATCH` (`FAIL`). |
| **Stage 1: Part-10** | **P10-03** | Missing required Group `0002` tag (e.g., `ImplementationClassUID`) | `MISSING_REQUIRED_META_TAG` (`FAIL`). |
| **Stage 2: IOD** | **IOD-01** | Unrecognized / fabricated `SOPClassUID` | `UNRECOGNIZED_SOP_CLASS` (`FAIL`). |
| **Stage 2: IOD** | **IOD-02** | Partially populated User-Optional (`U`) module missing internal Type 1/2 tags | Stage 2 `FAIL` on optional module + Stage 3 missing Type 1/2. |
| **Stage 3: Element** | **ELM-05** | VR lexical format errors (`DA="20261345"`, `TM="259999"`, `AS="67X"`, `CS="mr"`, `UI="1.2.0840.1"`, `DS="not_a_num"`) | `INVALID_VR_FORMAT` / `INVALID_UID_FORMAT` (`FAIL`). |
| **Stage 3: Element** | **ELM-06** | Max VR length exceeded (e.g., `SH` > 16 chars, `LO` > 64 chars) | `MAX_LENGTH_EXCEEDED` (`FAIL`). |
| **Stage 3: Element** | **ELM-07** | Enumerated Value violation (`PatientSex = "X"`) vs. Defined Term extension | `ENUMERATED_VALUE_VIOLATION` (`FAIL`) / `NON_STANDARD_DEFINED_TERM` (`WARN`). |
| **Stage 3: Element** | **ELM-08** | Step-multiplicity VM violation (e.g., odd count for a `2-2n` attribute) | `VM_MISMATCH` (`FAIL`). |
| **Stage 3: Element** | **ELM-09** | Orphan / unreserved Private Tag (delete Private Creator `(2001,0010)` while keeping `(2001,10xx)`) | `PRIVATE_TAG_UNRESERVED` (`FAIL`). |
| **Stage 3: Element** | **ELM-10** | Standard element outside active MR CIOD (inject CT tag `(0018,0060) KVP`) | `STANDARD_ELEMENT_NOT_IN_IOD` (`WARN`). |
| **Stage 3: Element** | **ELM-11** | Character set decode mismatch (non-Latin-1 bytes under `ISO_IR 100`) | `CHARSET_DECODE_ERROR` (`FAIL`). |
| **Stage 4: Pixels** | **PIX-04** | Uniform gray flat field (constant mid-gray value `2048`) | `GateStatus.BAD`, `DefectCode.UNIFORM_GRAY`. |
| **Stage 4: Pixels** | **PIX-05** | White noise / corrupted raw byte stream (12-bit stored uniform noise with full-range Window/Level; high top-8-bit entropy, low spatial correlation) | `GateStatus.BAD`, `DefectCode.WHITE_NOISE`. |
| **Stage 4: Pixels** | **PIX-06** | Horizontal sync / row-stride skew (progressive row shift) | `GateStatus.BAD`, `DefectCode.HORIZONTAL_SYNC_ERROR` + stride hint. |
| **Stage 4: Pixels** | **PIX-07** | Dimension / buffer-length mismatch (`Rows` or `Columns` modified without resizing `PixelData`) | `GateStatus.BAD`, `DefectCode.DIMENSION_MISMATCH`. |
| **Stage 4: Pixels** | **PIX-08a / PIX-08b** | `MONOCHROME1` polarity inversion with conflicting `(2050,0020) PresentationLUTShape` removed (`PIX-08a`: `4095` → displayed black → `ALL_BLACK`; `PIX-08b`: `0` → displayed white → `ALL_WHITE`) | Polarity-correct `ALL_BLACK` (`PIX-08a`) and `ALL_WHITE` (`PIX-08b`). |
| **Stage 4: Series** | **PIX-09a / PIX-09b** | Multi-slice series (`>= 5` cloned slices from `sample-mr`): leading `ALL_BLACK` edge slice (`PIX-09a`) vs. interior `ALL_BLACK` dropout (`PIX-09b`) | `PIX-09a` edge slice → downgraded to `SUSPECT` (`warning[BOUNDARY_AIR_SLICE]` preserving `ALL_BLACK` in `defect_codes` & notes, exit `0`); `PIX-09b` interior slice → remains `BAD` (`error[ALL_BLACK]`, exit `1`). |

---

## 5. Validator & CLI Enhancements Required

To satisfy all requirements above, the following enhancements to `gosmart-dck` will accompany the failure generator and verification harness (to be designed in detail during Implementation Planning):

1. **Mandatory GoSmart Dictionary Service (Fail-Fast):** Remove silent fallback in `ComplianceValidator`, `IodValidatorService`, and `ElementValidatorService` so unreachable/errored GoSmart Dictionary Service calls raise a clear runtime error (`DictionaryServiceError`) across CLI, REST API, and SDK.
2. **Configurable Patient Name (`PN`) Validator & Informational Skip Notice:** Add `GOSMART_DCK_PATIENT_NAME_POLICY` (defaulting to `standard` PS3.5 syntax only), enforce PS3.5 `PN` structural bounds, emit an informational compiler-style note whenever the extended full-name/ideographic/phonetic check is skipped, enforce full-name/ideographic/phonetic checks in `strict` mode, and cover both modes thoroughly in unit tests.
3. **Compiler-Style Diagnostic Formatter (Console + Log File):** Render Part-10, IOD, Element, Sequence, and Pixel findings (plus informational skip notices) in a structured compiler-error format with exact location, explanation, and `help:` fix recommendations — printed to the CLI console and saved to a readable diagnostic log file.
4. **Documentation Sync (`AGENTS.md`):** Update `README.md` and design documents under `docs/design/` to reflect the mandatory Dictionary Service behavior, the new `GOSMART_DCK_PATIENT_NAME_POLICY` setting, and the CLI compiler-style console/log diagnostic outputs.

---

## 6. Confirmed Decisions Summary

| Topic | Confirmed Decision |
| :--- | :--- |
| **Source & Output Files** | Never mutate `tests/assets/sample-mr/`; write self-describing fixtures + `manifest.json` into a persistent, gitignored local ephemeral folder without auto-deletion so users can run `dcmdump` and feed files manually into the CLI. |
| **Dictionary Service** | Required everywhere (online or user-hosted local instance). Unavailability is a hard runtime error with zero fallback. |
| **Patient Name (`PN`) Policy** | Configurable env var (`GOSMART_DCK_PATIENT_NAME_POLICY`), defaulting to PS3.5 syntax only (`standard`). Emit an informational compiler-style notice when the extended full-name/phonetic check is skipped; unit-test both modes. |
| **Incomplete Sequences** | Focus on logical/IOD sequence completeness; silent absorption of rare low-level binary delimiter errors by `pydicom` is acceptable. |
| **Scenario Coverage** | Include both Core (Section 4.1) and Extended (Section 4.2) scenarios thoroughly across all 4 validation stages. |
| **Diagnostic Output** | Compiler-style error/warning/info messages with actionable `help:` fix recommendations, printed to CLI console and persisted to a diagnostic log file. |

*Requirements are finalized and ready to move to Implementation Planning on your go-ahead.*
