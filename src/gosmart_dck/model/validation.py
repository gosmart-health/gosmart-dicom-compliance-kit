"""Immutable domain DTOs for the 4-stage DICOM compliance validation pipeline."""

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gosmart_dck.core.config import PatientNamePolicy
from gosmart_dck.model.pixel import FrameAssessment, QualityGateSummary


class DiagnosticSeverity(StrEnum):
    """Severity level for compiler-style notices and diagnostics."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ComplianceStatus(StrEnum):
    """Compliance outcome status emitted across IOD and Data Element checks."""

    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    CONDITIONAL_UNVERIFIED = "CONDITIONAL_UNVERIFIED"


class InstanceStatus(StrEnum):
    """Short overall diagnosis status for a single validated DICOM instance."""

    OK = "ok"
    WARN = "warn"
    ERROR = "error"


class ConditionType(StrEnum):
    """Type of condition attached to a conditional Module, Macro, or Element."""

    NONE = "NONE"
    STRUCTURED = "STRUCTURED"
    PROSE = "PROSE"


class ConditionEval(StrEnum):
    """Evaluation outcome for a conditional Module, Macro, or Element."""

    NA = "NA"
    MET = "MET"
    NOT_MET = "NOT_MET"
    CONDITIONAL_UNVERIFIED = "CONDITIONAL_UNVERIFIED"


class ContainerType(StrEnum):
    """Structural container category inside a DICOM Composite IOD."""

    MODULE = "MODULE"
    FUNC_GROUP_MACRO = "FUNC_GROUP_MACRO"
    MACRO = "MACRO"


class RequirementType(StrEnum):
    """DICOM PS3.5 attribute requirement type and diagnostic classifications."""

    TYPE_1 = "1"
    TYPE_1C = "1C"
    TYPE_2 = "2"
    TYPE_2C = "2C"
    TYPE_3 = "3"
    PRIVATE = "PRIVATE"
    UNEXPECTED = "UNEXPECTED"


class UnmappedElementCause(StrEnum):
    """Structured root cause for a standard DICOM element outside the active CIOD rules."""

    INACTIVE_CONDITIONAL_MODULE = "INACTIVE_CONDITIONAL_MODULE"
    RETIRED_ATTRIBUTE = "RETIRED_ATTRIBUTE"
    RETIRED_MODULE = "RETIRED_MODULE"
    OUT_OF_IOD_MODULE = "OUT_OF_IOD_MODULE"
    OUT_OF_IOD_UNKNOWN_MODULE = "OUT_OF_IOD_UNKNOWN_MODULE"
    UNKNOWN_STANDARD_TAG = "UNKNOWN_STANDARD_TAG"


class ReferencedModuleInfo(BaseModel):
    """Immutable reference to a DICOM module defining an out-of-IOD attribute."""

    model_config = ConfigDict(frozen=True)

    module_name: str
    module_id: str = ""
    is_retired: bool | None = None


class UnmappedElementContext(BaseModel):
    """Zero-PHI structured context explaining why a standard element triggered STANDARD_ELEMENT_NOT_IN_IOD."""

    model_config = ConfigDict(frozen=True)

    cause: UnmappedElementCause
    ciod_name: str = ""
    sop_class_uid: str = ""
    ciod_retired: bool = False
    attribute_retired: bool | None = None
    referenced_modules: tuple[ReferencedModuleInfo, ...] = ()
    referenced_module_retired: bool | None = None
    inactive_ciod_module_name: str = ""
    inactive_ciod_module_usage: str = ""
    inactive_ciod_module_condition_eval: ConditionEval = ConditionEval.NA
    in_ciod_at_other_path: bool = False


class ValidationOptions(BaseModel):
    """Per-request execution options for single-file and batch validation runs."""

    model_config = ConfigDict(frozen=True)

    redact_phi: bool = True
    write_csv_reports: bool = True
    evaluate_pixels: bool = True
    recursive: bool = True
    run_id: str | None = None
    patient_name_policy: PatientNamePolicy | None = None

    @field_validator("patient_name_policy", mode="before")
    @classmethod
    def _normalize_patient_name_policy(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        return value


class Part10Finding(BaseModel):
    """Single Stage 1 DICOM Part-10 framing or meta-header finding."""

    model_config = ConfigDict(frozen=True)

    code: str
    severity: ComplianceStatus
    detail: str
    tag: str | None = None


class Part10Assessment(BaseModel):
    """Aggregated Stage 1 Part-10 file structure assessment."""

    model_config = ConfigDict(frozen=True)

    valid: bool
    has_preamble: bool = False
    has_dicm_magic: bool = False
    transfer_syntax_uid: str | None = None
    media_storage_sop_class_uid: str | None = None
    media_storage_sop_instance_uid: str | None = None
    findings: tuple[Part10Finding, ...] = ()


class IodAssessment(BaseModel):
    """Stage 2 Module, Functional Group Macro, or Attribute Macro compliance row."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    instance_uid: str
    series_uid: str = ""
    file_name: str = ""
    sop_class_uid: str = ""
    ciod_name: str = ""
    information_entity: str = ""
    container_type: ContainerType = ContainerType.MODULE
    container_name: str
    usage: str
    condition_type: ConditionType = ConditionType.NONE
    condition_statement: str | None = None
    condition_eval: ConditionEval = ConditionEval.NA
    present: bool = False
    compliance_status: ComplianceStatus = ComplianceStatus.PASS
    finding_detail: str = ""


class ElementAssessment(BaseModel):
    """Stage 3 Data Element compliance row."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    instance_uid: str
    module_or_macro: str = ""
    attribute_path: str
    tag: str
    keyword: str = ""
    is_private: bool = False
    requirement_type: RequirementType = RequirementType.TYPE_3
    condition_eval: ConditionEval = ConditionEval.NA
    present: bool = False
    expected_vr: str = ""
    actual_vr: str = ""
    expected_vm: str = ""
    actual_vm: int | None = None
    value_byte_length: int | None = None
    display_value: str | None = None
    phi_redacted: bool = False
    compliance_status: ComplianceStatus = ComplianceStatus.PASS
    error_codes: tuple[str, ...] = ()
    finding_detail: str = ""
    unmapped_context: UnmappedElementContext | None = None


class ReportArtifactPaths(BaseModel):
    """Local filesystem paths for generated CSV compliance reports."""

    model_config = ConfigDict(frozen=True)

    report_dir: Path
    iod_csv_path: Path
    element_csv_path: Path
    pixel_csv_path: Path


class InstanceCsvPaths(BaseModel):
    """Local filesystem paths for a single instance's `{sop_uid}.{status}.{stage}.csv` reports."""

    model_config = ConfigDict(frozen=True)

    sop_instance_uid: str = ""
    file_stem: str
    status: InstanceStatus
    iod_csv_path: Path
    element_csv_path: Path
    pixel_csv_path: Path


class ReportUrls(BaseModel):
    """Relative REST download URLs for generated CSV compliance reports."""

    model_config = ConfigDict(frozen=True)

    iod_csv: str
    element_csv: str
    pixel_csv: str


class InlineCsvStreams(BaseModel):
    """Inline UTF-8 RFC 4180 CSV compliance report strings for SDK and REST responses."""

    model_config = ConfigDict(frozen=True)

    iod_csv: str | None = None
    element_csv: str | None = None
    pixel_csv: str | None = None


class DiagnosticNotice(BaseModel):
    """Zero-PHI informational or policy notice emitted during validation (e.g. skipped optional checks)."""

    model_config = ConfigDict(frozen=True)

    code: str
    severity: DiagnosticSeverity = DiagnosticSeverity.INFO
    stage: str = "Stage 3 (Element)"
    tag: str = ""
    keyword: str = ""
    detail: str
    help_text: str = ""


class FileValidationResult(BaseModel):
    """End-to-end 4-stage compliance validation result for a single DICOM instance."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    created_at: datetime
    expires_at: datetime | None = None
    file_name: str = ""
    sop_class_uid: str = ""
    sop_instance_uid: str = ""
    series_instance_uid: str = ""
    dictionary_version: str = "unknown"
    phi_redacted: bool = True
    warnings: tuple[str, ...] = ()
    info_notices: tuple[DiagnosticNotice, ...] = ()
    part10: Part10Assessment
    iod_assessments: tuple[IodAssessment, ...] = ()
    element_assessments: tuple[ElementAssessment, ...] = ()
    frame_assessments: tuple[FrameAssessment, ...] = ()
    quality_gate_summary: QualityGateSummary = Field(default_factory=QualityGateSummary)
    csv_streams: InlineCsvStreams = Field(default_factory=InlineCsvStreams)
    report_paths: ReportArtifactPaths | None = None
    report_urls: ReportUrls | None = None


class BatchValidationResult(BaseModel):
    """Aggregated compliance validation result across a multi-file or series batch run."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    created_at: datetime
    expires_at: datetime | None = None
    dictionary_version: str = "unknown"
    phi_redacted: bool = True
    warnings: tuple[str, ...] = ()
    info_notices: tuple[DiagnosticNotice, ...] = ()
    instances_evaluated: int = Field(default=0, ge=0)
    part10_valid_count: int = Field(default=0, ge=0)
    iod_pass_count: int = Field(default=0, ge=0)
    iod_fail_count: int = Field(default=0, ge=0)
    conditional_unverified_count: int = Field(default=0, ge=0)
    element_fail_count: int = Field(default=0, ge=0)
    element_warn_count: int = Field(default=0, ge=0)
    file_results: tuple[FileValidationResult, ...] = ()
    quality_gate_summary: QualityGateSummary = Field(default_factory=QualityGateSummary)
    csv_streams: InlineCsvStreams = Field(default_factory=InlineCsvStreams)
    report_paths: ReportArtifactPaths | None = None
    report_urls: ReportUrls | None = None
