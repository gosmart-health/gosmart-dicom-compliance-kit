"""Stage 3: Recursive DICOM Data Element, VR/VM/Length, CID, and Private Tag validation service."""

import re
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Final

from models.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
)
from pydicom.charset import convert_encodings
from pydicom.datadict import dictionary_has_tag, dictionary_keyword, dictionary_VM, dictionary_VR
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
    RequirementType,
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
_SINGLE_VALUED_TEXT_VRS: Final[frozenset[str]] = frozenset({"LT", "ST", "UT", "UR"})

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


@dataclass(frozen=True, slots=True)
class _ActiveRule:
    container_name: str
    container_usage: str
    container_cond_eval: ConditionEval
    segments: tuple[str, ...]
    spec: ElementRequirementSpec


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
    ) -> tuple[ElementAssessment, ...]:
        """Validate all expected and actual Data Elements using canonical colon-delimited attribute paths."""
        assessments, _ = self.validate_with_notices(
            dataset,
            run_id=run_id,
            ciod=ciod,
            redact_phi=redact_phi,
        )
        return assessments

    def validate_with_notices(
        self,
        dataset: Dataset,
        *,
        run_id: str,
        ciod: CiodSpecification | None,
        redact_phi: bool = True,
    ) -> tuple[tuple[ElementAssessment, ...], tuple[DiagnosticNotice, ...]]:
        """Validate all Data Elements and return both ElementAssessments and zero-PHI DiagnosticNotices."""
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

        active_rules = self._collect_active_rules(dataset, ciod)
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
            )
            assessments.extend(rule_rows)

        # 2. Traverse all actual Data Elements in dataset (catching Private Tags & Unexpected Standard Tags)
        self._traverse_actual_elements(
            current_ds=dataset,
            root_dataset=dataset,
            prefix="",
            run_id=run_id,
            instance_uid=instance_uid,
            has_ciod=ciod is not None,
            redactor=active_redactor,
            encodings=encodings,
            dict_cache=dict_cache,
            cid_cache=cid_cache,
            matched_concrete_paths=matched_concrete_paths,
            out_rows=assessments,
        )

        assessments.sort(key=lambda r: (r.attribute_path, r.tag, r.module_or_macro))
        notices = self._build_info_notices(assessments)
        return tuple(assessments), notices

    def _build_info_notices(self, assessments: Sequence[ElementAssessment]) -> tuple[DiagnosticNotice, ...]:
        if self._patient_name_policy != PatientNamePolicy.STANDARD:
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
                    "Set GOSMART_DCK_PATIENT_NAME_POLICY=strict to enforce Family^Given and "
                    "Ideographic/Phonetic component groups."
                ),
            ),
        )

    def _collect_active_rules(self, dataset: Dataset, ciod: CiodSpecification | None) -> list[_ActiveRule]:
        if ciod is None:
            return []

        deduped: dict[tuple[str, ...], _ActiveRule] = {}

        def register_specs(
            container_id: str,
            container_name: str,
            usage_code: str,
            cond_eval: ConditionEval,
            prefix_segments: tuple[str, ...] = (),
        ) -> None:
            if usage_code == "C" and cond_eval == ConditionEval.NOT_MET:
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

        return sorted(deduped.values(), key=lambda item: item.segments)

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
                    detail = f"Required Type {req_enum.value} attribute {_format_tag_parens(leaf_pattern)} is absent."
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
        has_ciod: bool,
        redactor: PhiRedactor,
        encodings: tuple[str, ...],
        dict_cache: dict[str, ElementDictionaryEntry | None],
        cid_cache: dict[str, ContextGroupSpecification | None],
        matched_concrete_paths: set[str],
        out_rows: list[ElementAssessment],
    ) -> None:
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
                            has_ciod=has_ciod,
                            redactor=redactor,
                            encodings=encodings,
                            dict_cache=dict_cache,
                            cid_cache=cid_cache,
                            matched_concrete_paths=matched_concrete_paths,
                            out_rows=out_rows,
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
    ) -> ElementAssessment:
        elem_hex = f"{elem.tag:08X}"
        is_private = elem.tag.is_private
        dict_entry = None if is_private else self._lookup_dict_entry(elem_hex, dict_cache)
        expected_vr, expected_vm, keyword = self._resolve_expected_meta(elem_hex, spec, dict_entry, elem=elem)
        actual_vr = (elem.VR or "").strip().upper()
        actual_vm = 0 if elem.is_empty else int(elem.VM)
        byte_len = self._estimate_value_byte_length(elem)

        error_codes: list[str] = []
        details: list[str] = []
        severity = ComplianceStatus.PASS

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
            flag(
                ComplianceStatus.WARN,
                "STANDARD_ELEMENT_NOT_IN_IOD",
                f"Standard element {_format_tag_parens(elem.tag)} ({keyword or 'unknown'}) is not part of active CIOD.",
            )

        # 2. Type 1 / Type 1C non-empty value check (REQ-FUN-005)
        if elem.is_empty:
            if req_type == RequirementType.TYPE_1 or (
                req_type == RequirementType.TYPE_1C and cond_eval == ConditionEval.MET
            ):
                flag(
                    ComplianceStatus.FAIL,
                    "EMPTY_TYPE_1_VALUE",
                    f"Type {req_type.value} attribute {_format_tag_parens(elem.tag)} must have a non-empty value.",
                )
            elif req_type == RequirementType.TYPE_1C and cond_eval == ConditionEval.CONDITIONAL_UNVERIFIED:
                flag(
                    ComplianceStatus.CONDITIONAL_UNVERIFIED,
                    "CONDITIONAL_TYPE_1C_EMPTY",
                    "Type 1C attribute is present with zero length under an unverified prose condition.",
                )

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
                flag=flag,
            )

            if dict_entry is not None:
                self._validate_domains_and_cid(
                    elem=elem,
                    dict_entry=dict_entry,
                    cid_cache=cid_cache,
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
        )

    def _validate_lexical_and_length(
        self,
        *,
        elem: DataElement,
        tag_hex: str,
        vr: str,
        encodings: tuple[str, ...],
        flag: Any,
    ) -> None:
        if not vr or vr == "SQ" or vr in _BULK_BINARY_VRS:
            return

        components = self._extract_components(elem, vr)
        max_len = None if vr == "PN" else _VR_MAX_COMPONENT_LENGTH.get(vr)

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
                    flag=flag,
                )
            elif vr == "DA" and not _REGEX_DA.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid DA (Date) format '{stripped}'.")
            elif vr == "TM" and not _REGEX_TM.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid TM (Time) format '{stripped}'.")
            elif vr == "DT" and not _REGEX_DT.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid DT (DateTime) format '{stripped}'.")
            elif vr == "AS" and not _REGEX_AS.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid AS (Age String) format '{stripped}'.")
            elif vr == "IS":
                if not _REGEX_IS.match(stripped):
                    flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid IS (Integer String) '{stripped}'.")
                else:
                    int_val = int(stripped)
                    if int_val < -(2**31) or int_val > (2**31 - 1):
                        flag(ComplianceStatus.FAIL, "IS_OUT_OF_RANGE", "IS value exceeds 32-bit signed integer bounds.")
            elif vr == "DS" and not _REGEX_DS.match(stripped):
                flag(ComplianceStatus.FAIL, "INVALID_VR_FORMAT", f"Invalid DS (Decimal String) '{stripped}'.")
            elif vr == "CS" and not _REGEX_CS.match(comp_str.rstrip(" ")):
                flag(
                    ComplianceStatus.FAIL,
                    "INVALID_VR_FORMAT",
                    f"Invalid CS (Code String) characters in '{stripped}'.",
                )
            elif vr == "UI":
                clean_ui = comp_str.rstrip("\x00")
                if (
                    clean_ui.endswith(" ")
                    or not _REGEX_UI.match(clean_ui)
                    or any(len(part) > 1 and part.startswith("0") for part in clean_ui.split("."))
                ):
                    flag(ComplianceStatus.FAIL, "INVALID_UID_FORMAT", f"Invalid UI (UID) format '{clean_ui}'.")
            elif vr == "UR" and (" " in stripped or "://" not in stripped and not stripped.startswith("urn:")):
                flag(ComplianceStatus.WARN, "SUSPECT_UR_FORMAT", "UR value does not appear to be a valid URI/URL.")

    def _validate_pn_value(
        self,
        raw_value: str,
        *,
        is_patient_name_tag: bool,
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

        if self._patient_name_policy == PatientNamePolicy.STRICT and is_patient_name_tag:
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
        dict_entry: ElementDictionaryEntry,
        cid_cache: dict[str, ContextGroupSpecification | None],
        flag: Any,
    ) -> None:
        if elem.VR != "SQ":
            str_vals = [str(c).strip() for c in self._extract_components(elem, elem.VR) if str(c).strip()]
            if dict_entry.enumerated_values:
                allowed_enum = {v.strip() for v in dict_entry.enumerated_values}
                for val in str_vals:
                    if val not in allowed_enum:
                        flag(
                            ComplianceStatus.FAIL,
                            "ENUMERATED_VALUE_VIOLATION",
                            f"Value '{val}' is not in normative Enumerated Values {sorted(allowed_enum)}.",
                        )
            elif dict_entry.defined_terms:
                allowed_dt = {v.strip() for v in dict_entry.defined_terms}
                for val in str_vals:
                    if val not in allowed_dt:
                        flag(
                            ComplianceStatus.WARN,
                            "NON_STANDARD_DEFINED_TERM",
                            f"Value '{val}' is outside standard Defined Terms {sorted(allowed_dt)}.",
                        )

        if dict_entry.cid and elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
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
