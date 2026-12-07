"""Immutable domain DTOs for GoSmart Dictionary Service REST API contracts."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ModuleUsage(StrEnum):
    """DICOM PS3.3 Module or Functional Group Macro usage code."""

    MANDATORY = "M"
    CONDITIONAL = "C"
    USER_OPTIONAL = "U"


class ConditionOperator(StrEnum):
    """Structured predicate operators supported by ConditionEvaluatorService."""

    TAG_EQUALS = "TAG_EQUALS"
    TAG_IN = "TAG_IN"
    TAG_PRESENT = "TAG_PRESENT"
    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class ConditionExpr(BaseModel):
    """Machine-readable structured condition AST node returned by GoSmart Dictionary Service."""

    model_config = ConfigDict(frozen=True)

    operator: ConditionOperator
    tag: str | None = None
    value: str | None = None
    values: tuple[str, ...] = ()
    children: tuple["ConditionExpr", ...] = ()


class DictionaryServiceStatus(BaseModel):
    """Health and active DICOM edition metadata from GoSmart Dictionary Service."""

    model_config = ConfigDict(frozen=True)

    available: bool
    dictionary_version: str = Field(default="unknown")
    detail: str | None = None


class ModuleUsageSpec(BaseModel):
    """Normative CIOD Module usage specification."""

    model_config = ConfigDict(frozen=True)

    module_id: str
    module_name: str
    information_entity: str
    usage: ModuleUsage
    structured_condition: ConditionExpr | None = None
    conditional_statement: str | None = None


class FuncGroupMacroSpec(BaseModel):
    """Normative Multi-frame or Current Frame Functional Group Macro specification."""

    model_config = ConfigDict(frozen=True)

    macro_id: str
    macro_name: str
    usage: ModuleUsage
    scope: str = Field(default="SHARED_OR_PER_FRAME")
    structured_condition: ConditionExpr | None = None
    conditional_statement: str | None = None


class MacroIncludeSpec(BaseModel):
    """Reference to an Attribute Macro included inside a Module or parent Macro."""

    model_config = ConfigDict(frozen=True)

    macro_id: str
    macro_name: str
    usage: ModuleUsage = ModuleUsage.MANDATORY
    structured_condition: ConditionExpr | None = None
    conditional_statement: str | None = None


class CiodSpecification(BaseModel):
    """Composite IOD specification resolved from a SOP Class UID."""

    model_config = ConfigDict(frozen=True)

    sop_class_uid: str
    ciod_id: str
    ciod_name: str
    is_retired: bool = False
    modules: tuple[ModuleUsageSpec, ...] = ()
    func_group_macros: tuple[FuncGroupMacroSpec, ...] = ()


class ElementRequirementSpec(BaseModel):
    """Attribute requirement rule belonging to a DICOM Module or Macro."""

    model_config = ConfigDict(frozen=True)

    path: str
    tag: str
    requirement_type: str
    structured_condition: ConditionExpr | None = None
    conditional_statement: str | None = None
    nested_macros: tuple[MacroIncludeSpec, ...] = ()
    standard_url: str | None = None


class ElementDictionaryEntry(BaseModel):
    """Normative PS3.6 Data Element dictionary entry and PS3.15 confidentiality metadata."""

    model_config = ConfigDict(frozen=True)

    tag: str
    keyword: str
    allowed_vrs: tuple[str, ...]
    vm_spec: str
    is_retired: bool = False
    enumerated_values: tuple[str, ...] = ()
    defined_terms: tuple[str, ...] = ()
    cid: str | None = None
    ps315_confidentiality_basic: bool = False


class CodedConcept(BaseModel):
    """Single coded concept within a DICOM Context Group (CID)."""

    model_config = ConfigDict(frozen=True)

    coding_scheme_designator: str
    code_value: str
    code_meaning: str | None = None


class ContextGroupSpecification(BaseModel):
    """Normative DICOM PS3.16 Context Group (CID) specification."""

    model_config = ConfigDict(frozen=True)

    cid: str
    name: str
    is_extensible: bool = True
    concepts: frozenset[tuple[str, str]] = frozenset()
