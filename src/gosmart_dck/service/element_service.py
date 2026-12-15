"""Stage 3: Recursive DICOM Data Element, VR/VM/Length, CID, and Private Tag validation service."""

import datetime
import re
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Final

from models.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
)
from pydicom.charset import convert_encodings
from pydicom.datadict import dictionary_has_tag, dictionary_keyword, dictionary_VM, dictionary_VR, get_entry
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.multival import MultiValue
from pydicom.sequence import Sequence as DicomSequence

from gosmart_dck.core.config import PatientNamePolicy
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import PhiRedactor, normalize_dicom_tag
from gosmart_dck.model.validation import (
    ComplianceStatus,
    ConditionEval,
    ConditionType,
    DiagnosticNotice,
    DiagnosticSeverity,
    ElementAssessment,
    ReferencedModuleInfo,
    RequirementType,
    UnmappedElementCause,
    UnmappedElementContext,
)
from gosmart_dck.service.condition_service import ConditionEvaluatorService
from gosmart_dck.service.dictionary_protocol import DictionaryClient
from gosmart_dck.service.iod_service import matches_tag_pattern, strip_container_prefix

logger = get_logger(__name__)

_SHARED_FG_TAG_HEX: Final[str] = "52009229"
_PER_FRAME_FG_TAG_HEX: Final[str] = "52009230"
_MAX_DISPLAY_LEN: Final[int] = 120

_REQ_PRECEDENCE: Final[dict[str, int]] = {
    "1": 5,
    "1C": 4,
    "2": 3,
    "2C": 2,
    "3": 1,
}

# PS3.5 Table 6.2-1 maximum character/byte lengths per single VM component
_VR_MAX_COMPONENT_LENGTH: Final[dict[str, int]] = {
    "AE": 16,
    "AS": 4,
    "AT": 4,
    "CS": 16,
    "DA": 8,
    "DS": 16,
    "DT": 26,
    "FL": 4,
    "FD": 8,
    "IS": 12,
    "LO": 64,
    "LT": 10240,
    "PN": 64 * 3,
    "SH": 16,
    "SL": 4,
    "SS": 2,
    "ST": 1024,
    "SV": 8,
    "TM": 16,
    " UI".strip(): 64,
    "UL": 4,
    "US": 2,
    "UV": 8,
}

_BULK_BINARY_VRS: Final[frozenset[str]] = frozenset({"OB", "OD", "OF", "OL", "OV", "OW", "UN"})
_NUMERIC_BINARY_VRS: Final[frozenset[str]] = frozenset({"AT", "FD", "FL", "SL", "SS", "SV", "UL", "US", "UV"})
_SINGLE_VALUED_TEXT_VRS: Final[frozenset[str]] = frozenset({"LT", "ST", "UT", "UR"})
_INTEGER_VRS: Final[frozenset[str]] = frozenset({"IS", "SL", "SS", "SV", "UL", "US", "UV"})
_CODE_DOMAIN_VRS: Final[frozenset[str]] = frozenset({"CS", "SH", "LO"})

_REGEX_DA: Final[re.Pattern[str]] = re.compile(r"^\d{4}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])$")
_REGEX_TM: Final[re.Pattern[str]] = re.compile(r"^(?:[01]\d|2[0-3])(?:[0-5]\d(?:[0-5]\d(?:\.\d{1,6})?)?)?$")
_REGEX_DT: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}(?:0[1-9]|1[0-2])?(?:0[1-9]|[12]\d|3[01])?"
    r"(?:[01]\d|2[0-3])?(?:[0-5]\d)?(?:[0-5]\d(?:\.\d{1,6})?)?(?:[+-]\d{4})?$"
)
_REGEX_AS: Final[re.Pattern[str]] = re.compile(r"^\d{3}[DWMY]$")
_REGEX_IS: Final[re.Pattern[str]] = re.compile(r"^[+-]?\d+$")
_REGEX_DS: Final[re.Pattern[str]] = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_REGEX_CS: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_ ]+$")
_REGEX_UI: Final[re.Pattern[str]] = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
_REGEX_VM_RANGE: Final[re.Pattern[str]] = re.compile(r"^(\d+)(?:-(\d+)?(n)?)?$", re.IGNORECASE)
_SQ_INDEX_SUFFIX: Final[re.Pattern[str]] = re.compile(r"\[\d+\]$")
_REGEX_HEX_INT_TOKEN: Final[re.Pattern[str]] = re.compile(r"^[0-9A-F]{2,8}H$")
_REGEX_DEC_INT_TOKEN: Final[re.Pattern[str]] = re.compile(r"^[+-]?\d+$")
_REGEX_DESC_CS_TOKEN: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_]+(?: [A-Z0-9_]+)*$")
_REGEX_POSITIONAL_PRELUDE: Final[re.Pattern[str]] = re.compile(r"(?:\b(?:for\s+)?value\s+\d+\b|:\s*$)", re.IGNORECASE)
_DESC_PROSE_TERMINATORS: Final[tuple[str, ...]] = (
    "note",
    "required if",
    "if this attribute",
    "once this value",
    "shall ",
    "see section",
    "when this attribute",
    "this attribute",
    "enumerated values:",
    "defined terms:",
)
_PN_SKIPPED_DETAIL: Final[str] = (
    "INFO[PN_EXTENDED_CHECK_SKIPPED]: Extended PatientName full-name/ideographic/phonetic check skipped "
    "(policy=standard; use --patient-name-policy strict or GOSMART_DCK_PATIENT_NAME_POLICY=strict to enforce)."
)


def _is_valid_calendar_date(yyyymmdd: str) -> bool:
    """Return True iff an 8-digit YYYYMMDD string represents a real Gregorian calendar date."""
    if len(yyyymmdd) != 8 or not yyyymmdd.isdigit():
        return False
    try:
        datetime.date(int(yyyymmdd[0:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:8]))
    except ValueError:
        return False
    return True


def _normalize_domain_value(raw: str, vr: str) -> str:
    """Normalize a domain token or element value for membership comparison (handles hex/padded ints for numeric VRs)."""
    cleaned = raw.strip()
    if vr in _INTEGER_VRS:
        upper = cleaned.upper()
        if _REGEX_HEX_INT_TOKEN.match(upper):
            return str(int(upper[:-1], 16))
        if _REGEX_DEC_INT_TOKEN.match(cleaned):
            return str(int(cleaned))
    return cleaned


def _is_domain_token_line(line: str, vr: str) -> bool:
    """Return True if a PS3.3 description line is an unambiguous Enumerated Value / Defined Term token."""
    if not line:
        return False
    lower = line.lower()
    if lower in ("note", "notes") or lower.startswith("note:"):
        return False
    if vr in _INTEGER_VRS:
        return bool(_REGEX_HEX_INT_TOKEN.match(line.upper()) or _REGEX_DEC_INT_TOKEN.match(line))
    if vr in _CODE_DOMAIN_VRS:
        max_len = 16 if vr in ("CS", "SH") else 32
        return len(line) <= max_len and bool(_REGEX_DESC_CS_TOKEN.match(line))
    return False


def _is_domain_terminator_line(line: str) -> bool:
    """Return True if a PS3.3 description line begins trailing prose after an Enumerated Values / Defined Terms list."""
    lower = line.lower()
    if lower in ("note", "notes"):
        return True
    return any(lower.startswith(prefix) for prefix in _DESC_PROSE_TERMINATORS)


@lru_cache(maxsize=512)
def _parse_description_value_domain(
    description: str | None,
    vr: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Conservatively extract inline PS3.3 (enumerated_values, defined_terms) from ElementRequirementSpec.description.

    Skips positional multi-value sections (e.g., 'For Value 1:') and multi-branch duplicate headers to avoid
    false positives.
    """
    if not description or (vr not in _CODE_DOMAIN_VRS and vr not in _INTEGER_VRS):
        return (), ()

    lines = [raw.strip() for raw in description.splitlines()]
    enum_headers: list[int] = []
    dt_headers: list[int] = []
    for idx, line in enumerate(lines):
        lower = line.lower()
        if lower == "enumerated values:":
            enum_headers.append(idx)
        elif lower == "defined terms:":
            dt_headers.append(idx)

    def _extract_single_section(header_indices: list[int]) -> tuple[str, ...]:
        if len(header_indices) != 1:
            return ()
        header_idx = header_indices[0]
        # Skip if immediately preceded by a positional or conditional qualifier line (e.g., 'For Value 1:')
        for prev_idx in range(header_idx - 1, -1, -1):
            prev_line = lines[prev_idx]
            if not prev_line:
                continue
            if _REGEX_POSITIONAL_PRELUDE.search(prev_line):
                return ()
            break

        tokens: list[str] = []
        seen: set[str] = set()
        non_token_streak = 0
        for line in lines[header_idx + 1 :]:
            if not line:
                continue
            if _is_domain_terminator_line(line):
                break
            if _is_domain_token_line(line, vr):
                non_token_streak = 0
                if line not in seen:
                    seen.add(line)
                    tokens.append(line)
            else:
                non_token_streak += 1
                # A single prose description line after a token is normal (e.g., 'M' / 'male');
                # two consecutive non-token lines (or prose before any token) ends the value list.
                if not tokens or non_token_streak >= 2:
                    break
        return tuple(tokens)

    return _extract_single_section(enum_headers), _extract_single_section(dt_headers)


@dataclass(frozen=True, slots=True)
class _ActiveRule:
    container_name: str
    container_usage: str
    container_cond_eval: ConditionEval
    segments: tuple[str, ...]
    spec: ElementRequirementSpec


@dataclass(frozen=True, slots=True)
class _InactiveModuleRef:
    container_name: str
    container_id: str
    usage_code: str
    cond_eval: ConditionEval
    segments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _InactiveRuleIndex:
    exact: Mapping[tuple[str, ...], _InactiveModuleRef]
    wildcards: tuple[_InactiveModuleRef, ...]


def _concrete_path_to_segments(concrete_path: str) -> tuple[str, ...]:
    return tuple(_SQ_INDEX_SUFFIX.sub("", seg) for seg in concrete_path.split(":") if seg)


def _match_inactive_module(concrete_path: str, index: _InactiveRuleIndex | None) -> _InactiveModuleRef | None:
    if index is None:
        return None
    segs = _concrete_path_to_segments(concrete_path)
    exact_hit = index.exact.get(segs)
    if exact_hit is not None:
        return exact_hit
    for ref in index.wildcards:
        if len(ref.segments) != len(segs):
            continue
        try:
            if all(matches_tag_pattern(pat, int(seg, 16)) for pat, seg in zip(ref.segments, segs, strict=True)):
                return ref
        except ValueError:
            continue
    return None


def _extract_defining_modules(dict_entry: ElementDictionaryEntry | None) -> tuple[ReferencedModuleInfo, ...]:
    if dict_entry is None:
        return ()
    raw_modules = getattr(dict_entry, "defining_modules", None)
    if not raw_modules:
        raw_modules = getattr(dict_entry, "modules", None)
    if not raw_modules or isinstance(raw_modules, (str, bytes)):
        return ()

    seen: set[tuple[str, bool | None]] = set()
    resolved: list[ReferencedModuleInfo] = []
    for item in raw_modules:
        mod_name = ""
        mod_id = ""
        is_retired: bool | None = None
        if isinstance(item, str):
            mod_name = item.strip()
        elif isinstance(item, Mapping):
            mod_name = str(item.get("module_name") or item.get("name") or "").strip()
            mod_id = str(item.get("module_id") or item.get("id") or "").strip()
            raw_ret = item.get("is_retired", item.get("retired"))
            if raw_ret is not None:
                is_retired = bool(raw_ret)
        else:
            mod_name = str(getattr(item, "module_name", None) or getattr(item, "name", None) or "").strip()
            mod_id = str(getattr(item, "module_id", None) or getattr(item, "id", None) or "").strip()
            raw_ret = getattr(item, "is_retired", getattr(item, "retired", None))
            if raw_ret is not None:
                is_retired = bool(raw_ret)

        if not mod_name:
            continue
        dedup_key = (mod_name.lower(), is_retired)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        resolved.append(ReferencedModuleInfo(module_name=mod_name, module_id=mod_id, is_retired=is_retired))
    return tuple(resolved)


def _resolve_attribute_retired(tag_hex: str, dict_entry: ElementDictionaryEntry | None) -> bool | None:
    if dict_entry is not None:
        return bool(dict_entry.is_retired)
    if len(tag_hex) == 8 and "X" not in tag_hex:
        tag_int = int(tag_hex, 16)
        if dictionary_has_tag(tag_int):
            raw_retired = str(get_entry(tag_int)[3]).strip().lower()
            return raw_retired == "retired"
    return None


def _format_module_list(
    modules: Sequence[ReferencedModuleInfo],
    *,
    max_items: int,
    include_retirement: bool = False,
) -> str:
    if not modules:
        return ""
    shown = modules[:max_items]
    parts: list[str] = []
    for mod in shown:
        if include_retirement:
            ret_label = "yes" if mod.is_retired is True else ("no" if mod.is_retired is False else "unknown")
            parts.append(f"'{mod.module_name}' (retired={ret_label})")
        else:
            parts.append(mod.module_name)
    text = ", ".join(parts)
    remaining = len(modules) - len(shown)
    if remaining > 0:
        text = f"{text} (+{remaining} more)"
    return text


def _build_unmapped_assessment_context(
    *,
    tag_parens: str,
    tag_hex: str,
    concrete_path: str,
    keyword: str,
    ciod: CiodSpecification | None,
    dict_entry: ElementDictionaryEntry | None,
    inactive_ref: _InactiveModuleRef | None,
) -> tuple[str, UnmappedElementContext, str]:
    ciod_name = (ciod.ciod_name if ciod else "").strip()
    sop_class_uid = (ciod.sop_class_uid if ciod else "").strip()
    ciod_retired = bool(ciod.is_retired) if ciod is not None else False
    ciod_label = (
        f"CIOD '{ciod_name}' ({sop_class_uid})"
        if ciod_name and sop_class_uid
        else (f"CIOD '{ciod_name}'" if ciod_name else "active CIOD")
    )

    attribute_retired = _resolve_attribute_retired(tag_hex, dict_entry)
    referenced_modules = _extract_defining_modules(dict_entry)

    known_mod_flags = [mod.is_retired for mod in referenced_modules if mod.is_retired is not None]
    referenced_module_retired: bool | None
    if known_mod_flags and all(known_mod_flags):
        referenced_module_retired = True
    elif known_mod_flags and any(flag is False for flag in known_mod_flags):
        referenced_module_retired = False
    else:
        referenced_module_retired = None

    ciod_mod_ids = {m.module_id.strip().lower() for m in ciod.modules} if ciod else set()
    ciod_mod_names = {m.module_name.strip().lower() for m in ciod.modules} if ciod else set()
    shares_ciod_module = any(
        (m.module_id and m.module_id.lower() in ciod_mod_ids) or (m.module_name.lower() in ciod_mod_names)
        for m in referenced_modules
    )

    attr_ret_label = "yes" if attribute_retired is True else ("no" if attribute_retired is False else "unknown")

    if inactive_ref is not None:
        cause = UnmappedElementCause.INACTIVE_CONDITIONAL_MODULE
        mod_label = f"{inactive_ref.container_name} (inactive: {inactive_ref.cond_eval.value})"
        matched_ret: bool | None = None
        for mod in referenced_modules:
            if (mod.module_id and mod.module_id.lower() == inactive_ref.container_id.lower()) or (
                mod.module_name.lower() == inactive_ref.container_name.lower()
            ):
                matched_ret = mod.is_retired
                break
        if matched_ret is None:
            matched_ret = False
        mod_ret_label = "yes" if matched_ret else "no"
        detail = (
            f"Standard element {tag_parens} ({keyword or 'unknown'}) belongs to Conditional module "
            f"'{inactive_ref.container_name}' (module retired={mod_ret_label}; attribute retired={attr_ret_label}) "
            f"of active {ciod_label}, but the module condition evaluated {inactive_ref.cond_eval.value}."
        )
        ctx = UnmappedElementContext(
            cause=cause,
            ciod_name=ciod_name,
            sop_class_uid=sop_class_uid,
            ciod_retired=ciod_retired,
            attribute_retired=attribute_retired,
            referenced_modules=referenced_modules,
            referenced_module_retired=matched_ret,
            inactive_ciod_module_name=inactive_ref.container_name,
            inactive_ciod_module_usage=inactive_ref.usage_code,
            inactive_ciod_module_condition_eval=inactive_ref.cond_eval,
        )
        return mod_label, ctx, detail

    if attribute_retired is True:
        cause = UnmappedElementCause.RETIRED_ATTRIBUTE
        if referenced_modules:
            mod_short = _format_module_list(referenced_modules, max_items=3)
            suffix = "retired" if referenced_module_retired is True else "out-of-IOD"
            mod_label = f"{mod_short} ({suffix})"
            mods_desc = _format_module_list(referenced_modules, max_items=5, include_retirement=True)
            detail = (
                f"Standard element {tag_parens} ({keyword or 'unknown'}) is retired in DICOM PS3.6 "
                f"(attribute retired=yes); referenced module(s): {mods_desc}; not part of active {ciod_label}."
            )
        else:
            mod_label = f"Unmapped (retired; not in {ciod_name})" if ciod_name else "Unmapped (retired)"
            detail = (
                f"Standard element {tag_parens} ({keyword or 'unknown'}) is retired in DICOM PS3.6 "
                f"(attribute retired=yes) and is not part of active {ciod_label} "
                "(no active defining module in Dictionary Service)."
            )
    elif referenced_modules and referenced_module_retired is True:
        cause = UnmappedElementCause.RETIRED_MODULE
        mod_short = _format_module_list(referenced_modules, max_items=3)
        mod_label = f"{mod_short} (retired)"
        if len(referenced_modules) == 1:
            detail = (
                f"Standard element {tag_parens} ({keyword or 'unknown'}) belongs to retired DICOM module "
                f"'{referenced_modules[0].module_name}' (module retired=yes; attribute retired={attr_ret_label}), "
                f"which is not a module of {ciod_label}."
            )
        else:
            mods_desc = _format_module_list(referenced_modules, max_items=5, include_retirement=True)
            detail = (
                f"Standard element {tag_parens} ({keyword or 'unknown'}) belongs to retired DICOM modules "
                f"{mods_desc} (attribute retired={attr_ret_label}), none of which are modules of {ciod_label}."
            )
    elif referenced_modules:
        cause = UnmappedElementCause.OUT_OF_IOD_MODULE
        mod_short = _format_module_list(referenced_modules, max_items=3)
        mod_label = f"{mod_short} (out-of-IOD)"
        if len(referenced_modules) == 1:
            mod_ret = referenced_modules[0].is_retired
            mod_ret_label = "yes" if mod_ret is True else ("no" if mod_ret is False else "unknown")
            placement_clause = (
                f"which is not permitted at path '{concrete_path}' in {ciod_label}"
                if shares_ciod_module
                else f"which is not a module of {ciod_label}"
            )
            detail = (
                f"Active PS3.6 attribute {tag_parens} ({keyword or 'unknown'}) (attribute retired={attr_ret_label}) "
                f"belongs to module '{referenced_modules[0].module_name}' (module retired={mod_ret_label}), "
                f"{placement_clause}."
            )
        else:
            mods_desc = _format_module_list(referenced_modules, max_items=5, include_retirement=True)
            placement_clause = (
                f"not permitted at path '{concrete_path}' in {ciod_label}"
                if shares_ciod_module
                else f"none of which are modules of {ciod_label}"
            )
            detail = (
                f"Active PS3.6 attribute {tag_parens} ({keyword or 'unknown'}) (attribute retired={attr_ret_label}) "
                f"belongs to modules {mods_desc}; {placement_clause}."
            )
    elif attribute_retired is False:
        cause = UnmappedElementCause.OUT_OF_IOD_UNKNOWN_MODULE
        mod_label = f"Unmapped (not in {ciod_name})" if ciod_name else "Unmapped"
        detail = (
            f"Active PS3.6 attribute {tag_parens} ({keyword or 'unknown'}) (attribute retired=no) is not defined in "
            f"any active module of {ciod_label}; defining module & module retirement status not provided by "
            "Dictionary Service."
        )
    else:
        cause = UnmappedElementCause.UNKNOWN_STANDARD_TAG
        mod_label = f"Unmapped (not in {ciod_name})" if ciod_name else "Unmapped"
        detail = (
            f"Standard element {tag_parens} ({keyword or 'unknown'}) is not part of active {ciod_label}; "
            "attribute and defining module retirement status could not be determined."
        )

    ctx = UnmappedElementContext(
        cause=cause,
        ciod_name=ciod_name,
        sop_class_uid=sop_class_uid,
        ciod_retired=ciod_retired,
        attribute_retired=attribute_retired,
        referenced_modules=referenced_modules,
        referenced_module_retired=referenced_module_retired,
        in_ciod_at_other_path=shares_ciod_module,
    )
    return mod_label, ctx, detail


def _format_tag_parens(tag_hex_or_int: str | int) -> str:
    if isinstance(tag_hex_or_int, int):
        hex_str = f"{tag_hex_or_int:08X}"
    else:
        hex_str = normalize_dicom_tag(tag_hex_or_int)
    if len(hex_str) == 8:
        return f"({hex_str[:4]},{hex_str[4:]})"
    return hex_str


def _map_requirement_type(spec_code: str) -> RequirementType:
    cleaned = spec_code.strip().upper()
    if cleaned == "1":
        return RequirementType.TYPE_1
    if cleaned == "1C":
        return RequirementType.TYPE_1C
    if cleaned == "2":
        return RequirementType.TYPE_2
    if cleaned == "2C":
        return RequirementType.TYPE_2C
    return RequirementType.TYPE_3


def _is_ps315_phi_entry(entry: ElementDictionaryEntry | None) -> bool:
    if entry is None:
        return False
    if entry.ps315_confidentiality_basic:
        return True
    if entry.confidentiality_profile is not None:
        basic = entry.confidentiality_profile.basic_profile.strip().upper()
        if basic and any(ch in basic for ch in ("D", "Z", "X", "U")):
            return True
    return False


def _iter_elements(ds: Dataset) -> Iterator[DataElement]:
    """Safely yield converted DataElement instances from a Dataset without bypassing __getitem__."""
    for tag in list(ds.keys()):
        try:
            yield ds[tag]
        except ValueError, TypeError, KeyError, NotImplementedError, OverflowError:
            yield DataElement(tag, "UN", b"")


def _matching_elements(ds: Dataset, pattern_hex: str) -> list[DataElement]:
    """Return converted DataElements in ds whose tags match pattern_hex without decoding non-matching tags."""
    matched: list[DataElement] = []
    for tag in list(ds.keys()):
        if matches_tag_pattern(pattern_hex, int(tag)):
            try:
                matched.append(ds[tag])
            except ValueError, TypeError, KeyError, NotImplementedError, OverflowError:
                matched.append(DataElement(tag, "UN", b""))
    return matched


def _collect_present_standard_tags(ds: Dataset, out: set[str]) -> None:
    """Collect unique 8-hex non-private standard tags actually present in ds and nested SQ items."""
    for elem in _iter_elements(ds):
        if elem.tag.group == 0x0002 or elem.tag.is_private:
            continue
        out.add(f"{elem.tag:08X}")
        if elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
            for item_ds in elem.value:
                if isinstance(item_ds, Dataset):
                    _collect_present_standard_tags(item_ds, out)


class ElementValidatorService:
    """Recursively validates dataset attributes, SQ items, domains, CIDs, and private blocks (REQ-FUN-005..007)."""

    def __init__(
        self,
        dictionary_client: DictionaryClient,
        condition_evaluator: ConditionEvaluatorService | None = None,
        phi_redactor: PhiRedactor | None = None,
        *,
        patient_name_policy: PatientNamePolicy = PatientNamePolicy.STANDARD,
    ) -> None:
        self._dictionary_client = dictionary_client
        self._condition_evaluator = condition_evaluator or ConditionEvaluatorService()
        self._phi_redactor = phi_redactor or PhiRedactor()
        self._patient_name_policy = patient_name_policy

    def validate(
        self,
        dataset: Dataset,
        *,
        run_id: str,
        ciod: CiodSpecification | None,
        redact_phi: bool = True,
        patient_name_policy: PatientNamePolicy | None = None,
    ) -> tuple[ElementAssessment, ...]:
        """Validate all expected and actual Data Elements using canonical colon-delimited attribute paths."""
        assessments, _ = self.validate_with_notices(
            dataset,
            run_id=run_id,
            ciod=ciod,
            redact_phi=redact_phi,
            patient_name_policy=patient_name_policy,
        )
        return assessments

    def validate_with_notices(
        self,
        dataset: Dataset,
        *,
        run_id: str,
        ciod: CiodSpecification | None,
        redact_phi: bool = True,
        patient_name_policy: PatientNamePolicy | None = None,
    ) -> tuple[tuple[ElementAssessment, ...], tuple[DiagnosticNotice, ...]]:
        """Validate all Data Elements and return both ElementAssessments and zero-PHI DiagnosticNotices."""
        effective_pn_policy = self._patient_name_policy if patient_name_policy is None else patient_name_policy
        instance_uid = str(getattr(dataset, "SOPInstanceUID", "") or "").strip() or "unknown"
        active_redactor = PhiRedactor(enabled=redact_phi, extra_tags=self._phi_redactor.extra_tags)
        dict_cache: dict[str, ElementDictionaryEntry | None] = {}
        cid_cache: dict[str, ContextGroupSpecification | None] = {}
        encodings = self._resolve_encodings(dataset)

        present_tags: set[str] = set()
        _collect_present_standard_tags(dataset, present_tags)
        if len(present_tags) > 1:
            sorted_tags = sorted(present_tags)

            def _fetch_tag(tag_hex: str) -> tuple[str, ElementDictionaryEntry | None]:
                return tag_hex, self._dictionary_client.get_element_dictionary_entry(tag_hex)

            with ThreadPoolExecutor(max_workers=min(8, len(sorted_tags))) as pool:
                for tag_hex, entry in pool.map(_fetch_tag, sorted_tags):
                    dict_cache[tag_hex] = entry

        active_rules, inactive_index = self._collect_active_rules(dataset, ciod)
        matched_concrete_paths: set[str] = set()
        assessments: list[ElementAssessment] = []

        # 1. Evaluate normative CIOD requirement rules (skipping children inside absent parent SQs)
        for rule in active_rules:
            rule_rows = self._evaluate_rule(
                root_dataset=dataset,
                rule=rule,
                run_id=run_id,
                instance_uid=instance_uid,
                redactor=active_redactor,
                encodings=encodings,
                dict_cache=dict_cache,
                cid_cache=cid_cache,
                matched_concrete_paths=matched_concrete_paths,
                patient_name_policy=effective_pn_policy,
            )
            assessments.extend(rule_rows)

        # 2. Traverse all actual Data Elements in dataset (catching Private Tags & Unexpected Standard Tags)
        self._traverse_actual_elements(
            current_ds=dataset,
            root_dataset=dataset,
            prefix="",
            run_id=run_id,
            instance_uid=instance_uid,
            ciod=ciod,
            inactive_index=inactive_index,
            redactor=active_redactor,
            encodings=encodings,
            dict_cache=dict_cache,
            cid_cache=cid_cache,
            matched_concrete_paths=matched_concrete_paths,
            out_rows=assessments,
            patient_name_policy=effective_pn_policy,
        )

        assessments.sort(key=lambda r: (r.attribute_path, r.tag, r.module_or_macro))
        notices = self._build_info_notices(assessments, patient_name_policy=effective_pn_policy)
        return tuple(assessments), notices

    def _build_info_notices(
        self,
        assessments: Sequence[ElementAssessment],
        *,
        patient_name_policy: PatientNamePolicy,
    ) -> tuple[DiagnosticNotice, ...]:
        if patient_name_policy != PatientNamePolicy.STANDARD:
            return ()
        has_non_empty_patient_name = any(
            row.present
            and row.attribute_path == "00100010"
            and (row.actual_vm or 0) > 0
            and (row.value_byte_length or 0) > 0
            for row in assessments
        )
        if not has_non_empty_patient_name:
            return ()
        return (
            DiagnosticNotice(
                code="PN_EXTENDED_CHECK_SKIPPED",
                severity=DiagnosticSeverity.INFO,
                stage="Stage 3 (Element)",
                tag="(0010,0010)",
                keyword="PatientName",
                detail=(
                    "Extended PatientName full-name/ideographic/phonetic check was skipped "
                    "(policy=standard; PS3.5 syntax only)."
                ),
                help_text=(
                    "Pass --patient-name-policy strict or set GOSMART_DCK_PATIENT_NAME_POLICY=strict "
                    "to enforce Family^Given and Ideographic/Phonetic component groups."
                ),
            ),
        )

    def _collect_active_rules(
        self,
        dataset: Dataset,
        ciod: CiodSpecification | None,
    ) -> tuple[list[_ActiveRule], _InactiveRuleIndex]:
        if ciod is None:
            return [], _InactiveRuleIndex(exact=MappingProxyType({}), wildcards=())

        deduped: dict[tuple[str, ...], _ActiveRule] = {}
        inactive_exact: dict[tuple[str, ...], _InactiveModuleRef] = {}
        inactive_wildcards: list[_InactiveModuleRef] = []

        def index_inactive_specs(
            container_id: str,
            container_name: str,
            usage_code: str,
            cond_eval: ConditionEval,
            prefix_segments: tuple[str, ...] = (),
            visited: frozenset[str] = frozenset(),
        ) -> None:
            if container_id in visited:
                return
            next_visited = visited | {container_id}
            specs = self._safe_get_container_elements(container_id)
            if not specs:
                return
            for spec in specs:
                segs = prefix_segments + strip_container_prefix(spec.path, container_id)
                if not segs:
                    continue
                ref = _InactiveModuleRef(
                    container_name=container_name,
                    container_id=container_id,
                    usage_code=usage_code,
                    cond_eval=cond_eval,
                    segments=segs,
                )
                if any("X" in seg for seg in segs):
                    inactive_wildcards.append(ref)
                else:
                    inactive_exact.setdefault(segs, ref)
                for nested in spec.nested_macros:
                    index_inactive_specs(
                        nested.macro_id,
                        f"{container_name}:{nested.macro_name}",
                        usage_code,
                        cond_eval,
                        segs[:-1],
                        next_visited,
                    )

        def register_specs(
            container_id: str,
            container_name: str,
            usage_code: str,
            cond_eval: ConditionEval,
            prefix_segments: tuple[str, ...] = (),
        ) -> None:
            if usage_code == "C" and cond_eval == ConditionEval.NOT_MET:
                index_inactive_specs(container_id, container_name, usage_code, cond_eval, prefix_segments)
                return
            specs = self._safe_get_container_elements(container_id)
            if not specs:
                return

            # For optional ('U') or unverified conditional ('C') containers, only enforce element rules
            # when at least one top-level attribute of the container appears in the dataset.
            if usage_code == "U" or (usage_code == "C" and cond_eval == ConditionEval.CONDITIONAL_UNVERIFIED):
                if not self._container_has_any_match(dataset, container_id, specs, prefix_segments):
                    return

            for spec in specs:
                segs = prefix_segments + strip_container_prefix(spec.path, container_id)
                if not segs:
                    continue
                existing = deduped.get(segs)
                if existing is None or self._rule_priority(usage_code, spec) > self._rule_priority(
                    existing.container_usage, existing.spec
                ):
                    deduped[segs] = _ActiveRule(
                        container_name=container_name,
                        container_usage=usage_code,
                        container_cond_eval=cond_eval,
                        segments=segs,
                        spec=spec,
                    )
                for nested in spec.nested_macros:
                    n_usage = nested.usage.spec.strip().upper() or "M"
                    _, n_eval = self._eval_usage_condition(
                        dataset,
                        n_usage,
                        nested.structured_condition,
                        nested.conditional_statement,
                    )
                    register_specs(nested.macro_id, f"{container_name}:{nested.macro_name}", n_usage, n_eval, segs[:-1])

        for mod in ciod.modules:
            u_code = mod.usage.spec.strip().upper() or "U"
            _, c_eval = self._eval_usage_condition(
                dataset,
                u_code,
                mod.structured_condition,
                mod.conditional_statement,
            )
            register_specs(mod.module_id, mod.module_name, u_code, c_eval)

        has_shared_fg = int(_SHARED_FG_TAG_HEX, 16) in dataset
        has_per_frame_fg = int(_PER_FRAME_FG_TAG_HEX, 16) in dataset
        for fg in ciod.func_group_macros:
            u_code = fg.usage.spec.strip().upper() or "C"
            _, c_eval = self._eval_usage_condition(
                dataset,
                u_code,
                fg.structured_condition,
                fg.conditional_statement,
            )
            if has_shared_fg:
                register_specs(fg.macro_id, fg.macro_name, u_code, c_eval, (_SHARED_FG_TAG_HEX,))
            if has_per_frame_fg:
                register_specs(fg.macro_id, fg.macro_name, u_code, c_eval, (_PER_FRAME_FG_TAG_HEX,))

        inactive_index = _InactiveRuleIndex(
            exact=MappingProxyType(dict(inactive_exact)),
            wildcards=tuple(inactive_wildcards),
        )
        return sorted(deduped.values(), key=lambda item: item.segments), inactive_index

    def _evaluate_rule(
        self,
        *,
        root_dataset: Dataset,
        rule: _ActiveRule,
        run_id: str,
        instance_uid: str,
        redactor: PhiRedactor,
        encodings: tuple[str, ...],
        dict_cache: dict[str, ElementDictionaryEntry | None],
        cid_cache: dict[str, ContextGroupSpecification | None],
        matched_concrete_paths: set[str],
        patient_name_policy: PatientNamePolicy,
    ) -> list[ElementAssessment]:
        parent_contexts = self._resolve_parent_datasets(root_dataset, rule.segments[:-1])
        if not parent_contexts:
            # Parent SQ sequence is absent or empty -> prune child requirement checks
            return []

        leaf_pattern = rule.segments[-1]
        req_enum = _map_requirement_type(rule.spec.requirement_type.spec)
        rows: list[ElementAssessment] = []

        for parent_path, parent_ds in parent_contexts:
            matched_elems = _matching_elements(parent_ds, leaf_pattern)

            cond_eval = ConditionEval.NA
            if req_enum in (RequirementType.TYPE_1C, RequirementType.TYPE_2C):
                c_type, cond_eval = self._condition_evaluator.evaluate(
                    parent_ds if len(rule.segments) > 1 else root_dataset,
                    structured_condition=rule.spec.structured_condition,
                    conditional_statement=rule.spec.conditional_statement,
                )
                if c_type == ConditionType.NONE:
                    cond_eval = ConditionEval.CONDITIONAL_UNVERIFIED

            if not matched_elems:
                # Element is absent in this parent context
                if req_enum == RequirementType.TYPE_3:
                    continue
                if (
                    req_enum in (RequirementType.TYPE_1C, RequirementType.TYPE_2C)
                    and cond_eval == ConditionEval.NOT_MET
                ):
                    continue

                attr_path = f"{parent_path}:{leaf_pattern}" if parent_path else leaf_pattern
                cached_entry = dict_cache.get(normalize_dicom_tag(leaf_pattern))
                expected_vr, expected_vm, keyword = self._resolve_expected_meta(leaf_pattern, rule.spec, cached_entry)

                if req_enum in (RequirementType.TYPE_1, RequirementType.TYPE_2) or (
                    req_enum in (RequirementType.TYPE_1C, RequirementType.TYPE_2C) and cond_eval == ConditionEval.MET
                ):
                    status = ComplianceStatus.FAIL
                    code = f"MISSING_TYPE_{req_enum.value}"
                    cond_text = (rule.spec.conditional_statement or "").strip()
                    if req_enum in (RequirementType.TYPE_1C, RequirementType.TYPE_2C) and cond_text:
                        detail = (
                            f"Required Type {req_enum.value} attribute {_format_tag_parens(leaf_pattern)} "
                            f"is absent (condition met: {cond_text[:180]})."
                        )
                    else:
                        detail = (
                            f"Required Type {req_enum.value} attribute {_format_tag_parens(leaf_pattern)} is absent."
                        )
                    rows.append(
                        ElementAssessment(
                            run_id=run_id,
                            instance_uid=instance_uid,
                            module_or_macro=rule.container_name,
                            attribute_path=attr_path,
                            tag=_format_tag_parens(leaf_pattern),
                            keyword=keyword,
                            is_private=False,
                            requirement_type=req_enum,
                            condition_eval=cond_eval,
                            present=False,
                            expected_vr=expected_vr,
                            actual_vr="",
                            expected_vm=expected_vm,
                            compliance_status=status,
                            error_codes=(code,),
                            finding_detail=detail,
                        )
                    )
                elif cond_eval == ConditionEval.CONDITIONAL_UNVERIFIED:
                    # Only emit CONDITIONAL_UNVERIFIED for top-level or populated parent contexts with prose conditions
                    cond_text = (rule.spec.conditional_statement or "").strip()
                    rows.append(
                        ElementAssessment(
                            run_id=run_id,
                            instance_uid=instance_uid,
                            module_or_macro=rule.container_name,
                            attribute_path=attr_path,
                            tag=_format_tag_parens(leaf_pattern),
                            keyword=keyword,
                            is_private=False,
                            requirement_type=req_enum,
                            condition_eval=cond_eval,
                            present=False,
                            expected_vr=expected_vr,
                            actual_vr="",
                            expected_vm=expected_vm,
                            compliance_status=ComplianceStatus.CONDITIONAL_UNVERIFIED,
                            error_codes=(),
                            finding_detail=(
                                f"Type {req_enum.value} attribute absent; prose condition requires MANUAL_REVIEW"
                                + (f": {cond_text[:180]}" if cond_text else ".")
                            ),
                        )
                    )
                continue

            for elem in matched_elems:
                elem_hex = f"{elem.tag:08X}"
                concrete_path = f"{parent_path}:{elem_hex}" if parent_path else elem_hex
                matched_concrete_paths.add(concrete_path)
                rows.append(
                    self._assess_present_element(
                        elem=elem,
                        parent_ds=parent_ds,
                        root_dataset=root_dataset,
                        concrete_path=concrete_path,
                        module_or_macro=rule.container_name,
                        req_type=req_enum,
                        cond_eval=cond_eval,
                        spec=rule.spec,
                        run_id=run_id,
                        instance_uid=instance_uid,
                        redactor=redactor,
                        encodings=encodings,
                        dict_cache=dict_cache,
                        cid_cache=cid_cache,
                        patient_name_policy=patient_name_policy,
                    )
                )

        return rows

    def _traverse_actual_elements(
        self,
        *,
        current_ds: Dataset,
        root_dataset: Dataset,
        prefix: str,
        run_id: str,
        instance_uid: str,
        ciod: CiodSpecification | None,
        inactive_index: _InactiveRuleIndex | None,
        redactor: PhiRedactor,
        encodings: tuple[str, ...],
        dict_cache: dict[str, ElementDictionaryEntry | None],
        cid_cache: dict[str, ContextGroupSpecification | None],
        matched_concrete_paths: set[str],
        out_rows: list[ElementAssessment],
        patient_name_policy: PatientNamePolicy,
    ) -> None:
        has_ciod = ciod is not None
        for elem in _iter_elements(current_ds):
            if elem.tag.group == 0x0002:
                continue
            elem_hex = f"{elem.tag:08X}"
            concrete_path = f"{prefix}:{elem_hex}" if prefix else elem_hex

            if concrete_path not in matched_concrete_paths:
                is_private = elem.tag.is_private
                req_type = (
                    RequirementType.PRIVATE
                    if is_private
                    else (RequirementType.UNEXPECTED if has_ciod else RequirementType.TYPE_3)
                )
                out_rows.append(
                    self._assess_present_element(
                        elem=elem,
                        parent_ds=current_ds,
                        root_dataset=root_dataset,
                        concrete_path=concrete_path,
                        module_or_macro="Private" if is_private else ("Unmapped" if has_ciod else "LocalDictionary"),
                        req_type=req_type,
                        cond_eval=ConditionEval.NA,
                        spec=None,
                        run_id=run_id,
                        instance_uid=instance_uid,
                        redactor=redactor,
                        encodings=encodings,
                        dict_cache=dict_cache,
                        cid_cache=cid_cache,
                        ciod=ciod,
                        inactive_index=inactive_index,
                        patient_name_policy=patient_name_policy,
                    )
                )

            if elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
                for idx, item_ds in enumerate(elem.value):
                    if isinstance(item_ds, Dataset):
                        self._traverse_actual_elements(
                            current_ds=item_ds,
                            root_dataset=root_dataset,
                            prefix=f"{concrete_path}[{idx}]",
                            run_id=run_id,
                            instance_uid=instance_uid,
                            ciod=ciod,
                            inactive_index=inactive_index,
                            redactor=redactor,
                            encodings=encodings,
                            dict_cache=dict_cache,
                            cid_cache=cid_cache,
                            matched_concrete_paths=matched_concrete_paths,
                            out_rows=out_rows,
                            patient_name_policy=patient_name_policy,
                        )

    def _assess_present_element(
        self,
        *,
        elem: DataElement,
        parent_ds: Dataset,
        root_dataset: Dataset,
        concrete_path: str,
        module_or_macro: str,
        req_type: RequirementType,
        cond_eval: ConditionEval,
        spec: ElementRequirementSpec | None,
        run_id: str,
        instance_uid: str,
        redactor: PhiRedactor,
        encodings: tuple[str, ...],
        dict_cache: dict[str, ElementDictionaryEntry | None],
        cid_cache: dict[str, ContextGroupSpecification | None],
        ciod: CiodSpecification | None = None,
        inactive_index: _InactiveRuleIndex | None = None,
        patient_name_policy: PatientNamePolicy | None = None,
    ) -> ElementAssessment:
        effective_pn_policy = self._patient_name_policy if patient_name_policy is None else patient_name_policy
        elem_hex = f"{elem.tag:08X}"
        is_private = elem.tag.is_private
        dict_entry = None if is_private else self._lookup_dict_entry(elem_hex, dict_cache)
        expected_vr, expected_vm, keyword = self._resolve_expected_meta(elem_hex, spec, dict_entry, elem=elem)
        actual_vr = (elem.VR or "").strip().upper()
        actual_vm = 0 if elem.is_empty else int(elem.VM)
        byte_len = self._estimate_value_byte_length(elem)
        redact_detail_values = redactor.should_redact(
            tag=elem_hex,
            vr=actual_vr,
            ps315_confidentiality_basic=_is_ps315_phi_entry(dict_entry),
        )

        error_codes: list[str] = []
        details: list[str] = []
        severity = ComplianceStatus.PASS
        unmapped_ctx: UnmappedElementContext | None = None

        def flag(new_sev: ComplianceStatus, code: str, msg: str) -> None:
            nonlocal severity
            if code not in error_codes:
                error_codes.append(code)
            details.append(msg)
            if new_sev == ComplianceStatus.FAIL:
                severity = ComplianceStatus.FAIL
            elif new_sev == ComplianceStatus.WARN and severity != ComplianceStatus.FAIL:
                severity = ComplianceStatus.WARN
            elif new_sev == ComplianceStatus.CONDITIONAL_UNVERIFIED and severity == ComplianceStatus.PASS:
                severity = ComplianceStatus.CONDITIONAL_UNVERIFIED

        # 1. Private Tag Creator reservation check (REQ-FUN-007)
        if is_private:
            elem_num = elem.tag.element
            if elem_num >= 0x1000:
                creator_elem_num = (elem_num >> 8) & 0x00FF
                creator_tag = (elem.tag.group << 16) | creator_elem_num
                if creator_tag not in parent_ds or parent_ds[creator_tag].is_empty:
                    flag(
                        ComplianceStatus.FAIL,
                        "PRIVATE_TAG_UNRESERVED",
                        f"Private tag {_format_tag_parens(elem.tag)} lacks reserving Private Creator "
                        f"{_format_tag_parens(creator_tag)}.",
                    )
        elif req_type == RequirementType.UNEXPECTED:
            inactive_ref = _match_inactive_module(concrete_path, inactive_index)
            mod_label, unmapped_ctx, unmapped_detail = _build_unmapped_assessment_context(
                tag_parens=_format_tag_parens(elem.tag),
                tag_hex=elem_hex,
                concrete_path=concrete_path,
                keyword=keyword,
                ciod=ciod,
                dict_entry=dict_entry,
                inactive_ref=inactive_ref,
            )
            module_or_macro = mod_label
            flag(
                ComplianceStatus.WARN,
                "STANDARD_ELEMENT_NOT_IN_IOD",
                unmapped_detail,
            )

        # 2. Type 1 / Type 1C non-empty value check & Type 2 / 2C zero-length clarity (REQ-FUN-005)
        effectively_empty = self._is_effectively_empty(elem, actual_vr)
        if effectively_empty:
            if req_type == RequirementType.TYPE_1 or (
                req_type == RequirementType.TYPE_1C and cond_eval == ConditionEval.MET
            ):
                cond_text = (spec.conditional_statement or "").strip() if spec is not None else ""
                if req_type == RequirementType.TYPE_1C and cond_text:
                    empty_msg = (
                        f"Type {req_type.value} attribute {_format_tag_parens(elem.tag)} "
                        f"must have a non-empty value (condition met: {cond_text[:180]})."
                    )
                else:
                    empty_msg = (
                        f"Type {req_type.value} attribute {_format_tag_parens(elem.tag)} must have a non-empty value."
                    )
                flag(
                    ComplianceStatus.FAIL,
                    "EMPTY_TYPE_1_VALUE",
                    empty_msg,
                )
            elif req_type == RequirementType.TYPE_1C and cond_eval == ConditionEval.CONDITIONAL_UNVERIFIED:
                flag(
                    ComplianceStatus.WARN,
                    "CONDITIONAL_TYPE_1C_EMPTY",
                    "Type 1C attribute is present with zero length under an unverified prose condition.",
                )
            elif elem.is_empty and req_type == RequirementType.TYPE_2:
                details.append("Present with zero-length value (permitted for Type 2).")
            elif elem.is_empty and req_type == RequirementType.TYPE_2C and cond_eval == ConditionEval.MET:
                details.append("Present with zero-length value (permitted for Type 2C when condition is MET).")

        # 3. Normative VR check with polymorphic resolution (REQ-FUN-006)
        allowed_vrs = self._resolve_allowed_vrs(elem_hex, dict_entry, root_dataset)
        if not is_private and allowed_vrs and actual_vr and actual_vr not in allowed_vrs:
            flag(
                ComplianceStatus.FAIL,
                "VR_MISMATCH",
                f"Actual VR '{actual_vr}' does not match normative VR '{' or '.join(allowed_vrs)}'.",
            )

        # 4. VM, lexical format, max length, charset, domain & CID checks when non-empty
        if not elem.is_empty:
            if not is_private and expected_vm and actual_vr != "SQ" and actual_vr not in _BULK_BINARY_VRS:
                if not self._matches_vm(actual_vm, expected_vm):
                    flag(
                        ComplianceStatus.FAIL,
                        "VM_MISMATCH",
                        f"Actual VM {actual_vm} violates normative VM '{expected_vm}'.",
                    )

            vr_for_checks = actual_vr or (allowed_vrs[0] if allowed_vrs else "")
            self._validate_lexical_and_length(
                elem=elem,
                tag_hex=elem_hex,
                vr=vr_for_checks,
                encodings=encodings,
                redact_detail_values=redact_detail_values,
                patient_name_policy=effective_pn_policy,
                details=details,
                flag=flag,
            )

            if dict_entry is not None or spec is not None:
                self._validate_domains_and_cid(
                    elem=elem,
                    vr=vr_for_checks,
                    spec=spec,
                    dict_entry=dict_entry,
                    cid_cache=cid_cache,
                    redact_detail_values=redact_detail_values,
                    flag=flag,
                )

        if req_type in (RequirementType.TYPE_1C, RequirementType.TYPE_2C) and (
            cond_eval == ConditionEval.CONDITIONAL_UNVERIFIED and severity == ComplianceStatus.PASS
        ):
            severity = ComplianceStatus.CONDITIONAL_UNVERIFIED
            details.append("Present in dataset; prose condition marked CONDITIONAL_UNVERIFIED for MANUAL_REVIEW.")

        raw_display = self._format_display_value(elem)
        masked_display, phi_redacted = redactor.redact_value(
            raw_display,
            tag=elem_hex,
            vr=actual_vr,
            ps315_confidentiality_basic=_is_ps315_phi_entry(dict_entry),
        )

        return ElementAssessment(
            run_id=run_id,
            instance_uid=instance_uid,
            module_or_macro=module_or_macro,
            attribute_path=concrete_path,
            tag=_format_tag_parens(elem.tag),
            keyword=keyword,
            is_private=is_private,
            requirement_type=req_type,
            condition_eval=cond_eval,
            present=True,
            expected_vr=expected_vr,
            actual_vr=actual_vr,
            expected_vm=expected_vm,
            actual_vm=actual_vm,
            value_byte_length=byte_len,
            display_value=masked_display,
            phi_redacted=phi_redacted,
            compliance_status=severity,
            error_codes=tuple(error_codes),
            finding_detail=" ".join(details),
            unmapped_context=unmapped_ctx,
        )

    def _validate_lexical_and_length(
        self,
        *,
        elem: DataElement,
        tag_hex: str,
        vr: str,
        encodings: tuple[str, ...],
        redact_detail_values: bool,
        patient_name_policy: PatientNamePolicy,
        details: list[str],
        flag: Any,
    ) -> None:
        if not vr or vr == "SQ" or vr in _BULK_BINARY_VRS:
            return

        components = self._extract_components(elem, vr)
        max_len = None if vr == "PN" else _VR_MAX_COMPONENT_LENGTH.get(vr)
        pn_skip_recorded = False

        def _safe_val(val: str) -> str:
            return "[REDACTED]" if redact_detail_values else f"'{val}'"

        for comp in components:
            if isinstance(comp, bytes):
                try:
                    decoded = comp.decode(encodings[0])
                except UnicodeDecodeError:
                    flag(
                        ComplianceStatus.FAIL,
                        "CHARSET_DECODE_ERROR",
                        f"Failed to decode raw bytes under SpecificCharacterSet '{encodings[0]}'.",
                    )
                    continue
                comp_str = decoded
            else:
                comp_str = str(comp)
                if "\ufffd" in comp_str:
                    flag(
                        ComplianceStatus.FAIL,
                        "CHARSET_DECODE_ERROR",
                        f"String contains replacement characters after decoding under SpecificCharacterSet "
                        f"'{encodings[0]}'.",
                    )

            if max_len is not None and vr not in ("FL", "FD", "SL", "SS", "SV", "UL", "US", "UV", "AT"):
                if len(comp_str) > max_len:
                    flag(
                        ComplianceStatus.FAIL,
                        "MAX_LENGTH_EXCEEDED",
                        f"Value length {len(comp_str)} exceeds PS3.5 maximum {max_len} for VR '{vr}'.",
                    )

            stripped = comp_str.strip()
            if not stripped:
                continue

            if vr == "PN":
                self._validate_pn_value(
                    comp_str,
                    is_patient_name_tag=(tag_hex == "00100010"),
                    patient_name_policy=patient_name_policy,
                    flag=flag,
                )
                if tag_hex == "00100010" and patient_name_policy == PatientNamePolicy.STANDARD and not pn_skip_recorded:
                    details.append(_PN_SKIPPED_DETAIL)
                    pn_skip_recorded = True
            elif vr == "DA" and (not _REGEX_DA.match(stripped) or not _is_valid_calendar_date(stripped)):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid DA (Date) format {_safe_val(stripped)}.")
            elif vr == "TM" and not _REGEX_TM.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid TM (Time) format {_safe_val(stripped)}.")
            elif vr == "DT" and (
                not _REGEX_DT.match(stripped)
                or (len(stripped) >= 8 and stripped[:8].isdigit() and not _is_valid_calendar_date(stripped[:8]))
            ):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid DT (DateTime) format {_safe_val(stripped)}.")
            elif vr == "AS" and not _REGEX_AS.match(stripped):
                flag(
                    ComplianceStatus.FAIL,
                    "INVALID_VR_FORMAT",
                    f"Invalid AS (Age String) format {_safe_val(stripped)}.",
                )
            elif vr == "IS":
                if not _REGEX_IS.match(stripped):
                    flag(
                        ComplianceStatus.FAIL,
                        "INVALID_VR_FORMAT",
                        f"Invalid IS (Integer String) {_safe_val(stripped)}.",
                    )
                else:
                    int_val = int(stripped)
                    if int_val < -(2**31) or int_val > (2**31 - 1):
                        flag(ComplianceStatus.FAIL, "IS_OUT_OF_RANGE", "IS value exceeds 32-bit signed integer bounds.")
            elif vr == "DS" and not _REGEX_DS.match(stripped):
                flag(
                    ComplianceStatus.FAIL,
                    "INVALID_VR_FORMAT",
                    f"Invalid DS (Decimal String) {_safe_val(stripped)}.",
                )
            elif vr == "CS" and not _REGEX_CS.match(comp_str.rstrip(" ")):
                flag(
                    ComplianceStatus.FAIL,
                    "INVALID_VR_FORMAT",
                    f"Invalid CS (Code String) characters in {_safe_val(stripped)}.",
                )
            elif vr == "UI":
                clean_ui = comp_str.rstrip("\x00")
                if (
                    clean_ui.endswith(" ")
                    or not _REGEX_UI.match(clean_ui)
                    or any(len(part) > 1 and part.startswith("0") for part in clean_ui.split("."))
                ):
                    flag(
                        ComplianceStatus.FAIL,
                        "INVALID_UID_FORMAT",
                        f"Invalid UI (UID) format {_safe_val(clean_ui)}.",
                    )
            elif vr == "UR" and (" " in stripped or "://" not in stripped and not stripped.startswith("urn:")):
                flag(ComplianceStatus.WARN, "SUSPECT_UR_FORMAT", "UR value does not appear to be a valid URI/URL.")

    def _validate_pn_value(
        self,
        raw_value: str,
        *,
        is_patient_name_tag: bool,
        patient_name_policy: PatientNamePolicy,
        flag: Any,
    ) -> None:
        groups = raw_value.split("=")
        if len(groups) > 3:
            flag(
                ComplianceStatus.FAIL,
                "PN_TOO_MANY_GROUPS",
                f"PN value has {len(groups)} component groups separated by '=' (PS3.5 maximum is 3).",
            )

        for idx, group in enumerate(groups):
            if len(group) > 64:
                flag(
                    ComplianceStatus.FAIL,
                    "MAX_LENGTH_EXCEEDED",
                    f"PN component group #{idx + 1} length {len(group)} exceeds PS3.5 maximum 64.",
                )
            components = group.split("^")
            if len(components) > 5:
                flag(
                    ComplianceStatus.FAIL,
                    "PN_TOO_MANY_COMPONENTS",
                    f"PN component group #{idx + 1} has {len(components)} '^' components (PS3.5 maximum is 5).",
                )

        if patient_name_policy == PatientNamePolicy.STRICT and is_patient_name_tag:
            g0_parts = groups[0].split("^") if groups else []
            family = g0_parts[0].strip() if len(g0_parts) >= 1 else ""
            given = g0_parts[1].strip() if len(g0_parts) >= 2 else ""
            if not family or not given:
                flag(
                    ComplianceStatus.FAIL,
                    "PN_MISSING_FULL_NAME",
                    "PatientName (0010,0010) under strict policy requires non-empty Family^Given in Alphabetic group.",
                )

            ideo_present = len(groups) >= 2 and any(part.strip() for part in groups[1].split("^"))
            if not ideo_present:
                flag(
                    ComplianceStatus.FAIL,
                    "PN_MISSING_IDEOGRAPHIC_GROUP",
                    "PatientName (0010,0010) under strict policy requires a non-empty Ideographic group (group 2).",
                )

            phon_present = len(groups) >= 3 and any(part.strip() for part in groups[2].split("^"))
            if not phon_present:
                flag(
                    ComplianceStatus.FAIL,
                    "PN_MISSING_PHONETIC_GROUP",
                    "PatientName (0010,0010) under strict policy requires a non-empty Phonetic group (group 3).",
                )

    def _validate_domains_and_cid(
        self,
        *,
        elem: DataElement,
        vr: str,
        spec: ElementRequirementSpec | None,
        dict_entry: ElementDictionaryEntry | None,
        cid_cache: dict[str, ContextGroupSpecification | None],
        redact_detail_values: bool,
        flag: Any,
    ) -> None:
        if elem.VR != "SQ":
            effective_vr = (vr or elem.VR or "").strip().upper()
            enum_values: tuple[str, ...] = tuple(dict_entry.enumerated_values) if dict_entry is not None else ()
            defined_terms: tuple[str, ...] = tuple(dict_entry.defined_terms) if dict_entry is not None else ()
            if not enum_values and not defined_terms and spec is not None and spec.description:
                enum_values, defined_terms = _parse_description_value_domain(spec.description, effective_vr)

            str_vals = [str(c).strip() for c in self._extract_components(elem, effective_vr) if str(c).strip()]
            if enum_values:
                allowed_display = sorted({v.strip() for v in enum_values if v.strip()})
                allowed_norm = {_normalize_domain_value(v, effective_vr) for v in enum_values if v.strip()}
                for val in str_vals:
                    if _normalize_domain_value(val, effective_vr) not in allowed_norm:
                        val_label = "[REDACTED]" if redact_detail_values else f"'{val}'"
                        flag(
                            ComplianceStatus.FAIL,
                            "ENUMERATED_VALUE_VIOLATION",
                            f"Value {val_label} is not in normative Enumerated Values {allowed_display}.",
                        )
            elif defined_terms:
                allowed_display = sorted({v.strip() for v in defined_terms if v.strip()})
                allowed_norm = {_normalize_domain_value(v, effective_vr) for v in defined_terms if v.strip()}
                for val in str_vals:
                    if _normalize_domain_value(val, effective_vr) not in allowed_norm:
                        val_label = "[REDACTED]" if redact_detail_values else f"'{val}'"
                        flag(
                            ComplianceStatus.WARN,
                            "NON_STANDARD_DEFINED_TERM",
                            f"Value {val_label} is outside standard Defined Terms {allowed_display}.",
                        )

        if dict_entry is not None and dict_entry.cid and elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
            cid_spec = self._lookup_cid(dict_entry.cid, cid_cache)
            if cid_spec is not None and cid_spec.concepts:
                for item in elem.value:
                    if not isinstance(item, Dataset):
                        continue
                    code_val = str(getattr(item, "CodeValue", "") or "").strip()
                    scheme = str(getattr(item, "CodingSchemeDesignator", "") or "").strip()
                    if not code_val or not scheme:
                        flag(
                            ComplianceStatus.FAIL,
                            "INCOMPLETE_CODE_SEQUENCE_ITEM",
                            f"Code Sequence item for {cid_spec.cid} is missing CodeValue or CodingSchemeDesignator.",
                        )
                        continue
                    if (scheme, code_val) not in cid_spec.concepts:
                        sev = ComplianceStatus.WARN if cid_spec.is_extensible else ComplianceStatus.FAIL
                        code = "CID_EXTENDED_CONCEPT" if cid_spec.is_extensible else "CID_CONCEPT_VIOLATION"
                        flag(
                            sev,
                            code,
                            f"Coded concept ({scheme}, {code_val}) is not in Context Group {cid_spec.cid} "
                            f"({'extensible' if cid_spec.is_extensible else 'non-extensible'}).",
                        )

    def _resolve_parent_datasets(
        self,
        root_dataset: Dataset,
        parent_segments: tuple[str, ...],
    ) -> list[tuple[str, Dataset]]:
        contexts: list[tuple[str, Dataset]] = [("", root_dataset)]
        for seg_pattern in parent_segments:
            next_contexts: list[tuple[str, Dataset]] = []
            for prefix, ds in contexts:
                for elem in _matching_elements(ds, seg_pattern):
                    if elem.VR != "SQ" or not isinstance(elem.value, DicomSequence) or len(elem.value) == 0:
                        continue
                    elem_hex = f"{elem.tag:08X}"
                    sq_path = f"{prefix}:{elem_hex}" if prefix else elem_hex
                    for idx, item_ds in enumerate(elem.value):
                        if isinstance(item_ds, Dataset):
                            next_contexts.append((f"{sq_path}[{idx}]", item_ds))
            contexts = next_contexts
            if not contexts:
                return []
        return contexts

    def _container_has_any_match(
        self,
        dataset: Dataset,
        container_id: str,
        specs: Sequence[ElementRequirementSpec],
        prefix_segments: tuple[str, ...],
    ) -> bool:
        parents = self._resolve_parent_datasets(dataset, prefix_segments)
        if not parents:
            return False
        top_patterns: set[str] = set()
        for spec in specs:
            rel = strip_container_prefix(spec.path, container_id)
            if len(rel) == 1:
                top_patterns.add(rel[0])
        if not top_patterns:
            for spec in specs:
                rel = strip_container_prefix(spec.path, container_id)
                if rel:
                    top_patterns.add(rel[0])
        for _, ds in parents:
            for tag in ds.keys():
                if any(matches_tag_pattern(pat, int(tag)) for pat in top_patterns):
                    return True
        return False

    def _eval_usage_condition(
        self,
        dataset: Dataset,
        usage_code: str,
        structured_condition: Any,
        conditional_statement: str | None,
    ) -> tuple[ConditionType, ConditionEval]:
        if usage_code != "C":
            return ConditionType.NONE, ConditionEval.NA
        c_type, c_eval = self._condition_evaluator.evaluate(
            dataset,
            structured_condition=structured_condition,
            conditional_statement=conditional_statement,
        )
        if c_type == ConditionType.NONE:
            return ConditionType.PROSE, ConditionEval.CONDITIONAL_UNVERIFIED
        return c_type, c_eval

    def _safe_get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        return self._dictionary_client.get_container_elements(container_id)

    def _lookup_dict_entry(
        self,
        tag_hex: str,
        cache: dict[str, ElementDictionaryEntry | None],
    ) -> ElementDictionaryEntry | None:
        norm = normalize_dicom_tag(tag_hex)
        if norm in cache:
            return cache[norm]
        if "X" in norm:
            cache[norm] = None
            return None
        entry = self._dictionary_client.get_element_dictionary_entry(norm)
        cache[norm] = entry
        return entry

    def _lookup_cid(
        self,
        cid: str,
        cache: dict[str, ContextGroupSpecification | None],
    ) -> ContextGroupSpecification | None:
        key = cid.strip()
        if key in cache:
            return cache[key]
        spec = self._dictionary_client.get_context_group(key)
        cache[key] = spec
        return spec

    @staticmethod
    def _resolve_expected_meta(
        tag_hex: str,
        spec: ElementRequirementSpec | None,
        dict_entry: ElementDictionaryEntry | None,
        *,
        elem: DataElement | None = None,
    ) -> tuple[str, str, str]:
        if dict_entry is not None:
            vr = " or ".join(dict_entry.allowed_vrs)
            vm = dict_entry.vm_spec
            kw = dict_entry.keyword
            return vr, vm, kw

        kw = (spec.keyword if spec and spec.keyword else "") or ""
        vr = ""
        vm = ""
        if len(tag_hex) == 8 and "X" not in tag_hex:
            tag_int = int(tag_hex, 16)
            if dictionary_has_tag(tag_int):
                vr = dictionary_VR(tag_int)
                vm = dictionary_VM(tag_int)
                kw = kw or dictionary_keyword(tag_int)
        if not kw and elem is not None:
            kw = elem.keyword or (elem.name if elem.tag.is_private else "")
        return vr, vm, kw

    @staticmethod
    def _resolve_allowed_vrs(
        tag_hex: str,
        dict_entry: ElementDictionaryEntry | None,
        root_dataset: Dataset,
    ) -> tuple[str, ...]:
        if dict_entry is not None and dict_entry.allowed_vrs:
            vrs = dict_entry.allowed_vrs
        elif len(tag_hex) == 8 and "X" not in tag_hex:
            tag_int = int(tag_hex, 16)
            if not dictionary_has_tag(tag_int):
                return ()
            raw_vr = dictionary_VR(tag_int)
            vrs = tuple(part.strip().upper() for part in raw_vr.split("or") if part.strip())
        else:
            return ()

        # Context-dependent polymorphic VR resolution (PS3.5)
        if set(vrs) == {"US", "SS"} and 0x00280103 in root_dataset and not root_dataset[0x00280103].is_empty:
            try:
                pix_rep = int(root_dataset[0x00280103].value)
                return ("SS",) if pix_rep == 1 else ("US",)
            except TypeError, ValueError:
                return vrs
        if tag_hex == "7FE00010" and set(vrs) == {"OB", "OW"} and 0x00280100 in root_dataset:
            try:
                bits_alloc = int(root_dataset[0x00280100].value)
                if bits_alloc > 8:
                    return ("OW", "OB")
            except TypeError, ValueError:
                return vrs
        return vrs

    @staticmethod
    def _matches_vm(actual_vm: int, vm_spec: str) -> bool:
        cleaned = vm_spec.strip()
        if not cleaned or actual_vm == 0:
            return True
        match = _REGEX_VM_RANGE.match(cleaned)
        if not match:
            return True
        low = int(match.group(1))
        has_dash = "-" in cleaned
        high_str = match.group(2)
        is_n = match.group(3) is not None

        if not has_dash:
            return actual_vm == low
        if is_n:
            mult = int(high_str) if high_str else 1
            if actual_vm < low:
                return False
            return (actual_vm % mult) == 0 if mult > 1 else True
        if high_str:
            return low <= actual_vm <= int(high_str)
        return actual_vm >= low

    @staticmethod
    def _is_effectively_empty(elem: DataElement, vr: str) -> bool:
        """Return True if an element is empty or contains only whitespace/null-padding string components."""
        if elem.is_empty:
            return True
        if vr == "SQ" or vr in _BULK_BINARY_VRS or vr in _NUMERIC_BINARY_VRS:
            return False
        components = ElementValidatorService._extract_components(elem, vr)
        if not components:
            return True
        for comp in components:
            if isinstance(comp, bytes):
                if comp.strip(b" \x00"):
                    return False
            elif str(comp).strip(" \x00"):
                return False
        return True

    @staticmethod
    def _extract_components(elem: DataElement, vr: str) -> list[Any]:
        val = elem.value
        if val is None:
            return []
        if vr in _SINGLE_VALUED_TEXT_VRS:
            return [val]
        if isinstance(val, (MultiValue, list, tuple)):
            return list(val)
        return [val]

    @staticmethod
    def _estimate_value_byte_length(elem: DataElement) -> int:
        if elem.is_empty:
            return 0
        val = elem.value
        if isinstance(val, (bytes, bytearray, memoryview)):
            return len(val)
        if isinstance(val, DicomSequence):
            return len(val)
        if isinstance(val, (MultiValue, list, tuple)):
            rendered = "\\".join(str(v) for v in val)
            return len(rendered.encode("utf-8", errors="replace"))
        return len(str(val).encode("utf-8", errors="replace"))

    @staticmethod
    def _format_display_value(elem: DataElement) -> str:
        if elem.is_empty:
            return ""
        if elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
            return f"<SQ: {len(elem.value)} item(s)>"
        val = elem.value
        if isinstance(val, (bytes, bytearray, memoryview)):
            return f"<{len(val)} bytes>"
        if elem.VR in _BULK_BINARY_VRS:
            return f"<{len(str(val))} bytes>"
        if isinstance(val, (MultiValue, list, tuple)):
            rendered = "\\".join(str(v) for v in val)
        else:
            rendered = str(val)
        if len(rendered) > _MAX_DISPLAY_LEN:
            return rendered[: _MAX_DISPLAY_LEN - 3] + "..."
        return rendered

    @staticmethod
    def _resolve_encodings(dataset: Dataset) -> tuple[str, ...]:
        raw_cs = getattr(dataset, "SpecificCharacterSet", None)
        try:
            resolved = convert_encodings(raw_cs)
            if resolved:
                return tuple(resolved)
        except LookupError:
            pass
        return ("latin_1",)

    @staticmethod
    def _rule_priority(container_usage: str, spec: ElementRequirementSpec) -> tuple[int, int]:
        usage_rank = {"M": 3, "C": 2, "U": 1}.get(container_usage, 0)
        req_rank = _REQ_PRECEDENCE.get(spec.requirement_type.spec.strip().upper(), 0)
        return usage_rank, req_rank
