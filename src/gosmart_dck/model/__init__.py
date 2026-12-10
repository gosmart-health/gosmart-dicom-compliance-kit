"""Immutable Pydantic v2 domain models for GoSmart DICOM Compliance Kit.

Dictionary Service REST contract models are shared via the peer ``gosmart-models`` package
(``models.dictionary``) and re-exported here for convenience.
"""

from models.dictionary import (
    CiodSpecification,
    CodedConcept,
    ConditionExpr,
    ConditionOperator,
    ContextGroupSpecification,
    DictionaryServiceStatus,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    FuncGroupMacroSpec,
    MacroIncludeSpec,
    ModuleUsage,
    ModuleUsageSpec,
)

from gosmart_dck.model.health import HealthResponse, ServiceHealth
from gosmart_dck.model.job import BatchJobState, JobStatus
from gosmart_dck.model.pixel import (
    DecodeStatus,
    DefectCode,
    DefectCount,
    FrameAssessment,
    FrameInput,
    FrameMetrics,
    GateStatus,
    QualityGateSummary,
)
from gosmart_dck.model.validation import (
    BatchValidationResult,
    ComplianceStatus,
    ConditionEval,
    ConditionType,
    ContainerType,
    ElementAssessment,
    FileValidationResult,
    IodAssessment,
    Part10Assessment,
    Part10Finding,
    ReportArtifactPaths,
    ReportUrls,
    RequirementType,
    ValidationOptions,
)

__all__ = [
    "BatchJobState",
    "BatchValidationResult",
    "CiodSpecification",
    "CodedConcept",
    "ComplianceStatus",
    "ConditionEval",
    "ConditionExpr",
    "ConditionOperator",
    "ConditionType",
    "ContainerType",
    "ContextGroupSpecification",
    "DecodeStatus",
    "DefectCode",
    "DefectCount",
    "DictionaryServiceStatus",
    "ElementAssessment",
    "ElementDictionaryEntry",
    "ElementRequirementSpec",
    "FileValidationResult",
    "FrameAssessment",
    "FrameInput",
    "FrameMetrics",
    "FuncGroupMacroSpec",
    "GateStatus",
    "HealthResponse",
    "IodAssessment",
    "JobStatus",
    "MacroIncludeSpec",
    "ModuleUsage",
    "ModuleUsageSpec",
    "Part10Assessment",
    "Part10Finding",
    "QualityGateSummary",
    "ReportArtifactPaths",
    "ReportUrls",
    "RequirementType",
    "ServiceHealth",
    "ValidationOptions",
]
