"""Stage 2: Composite IOD, Module, Functional Group Macro, and Attribute Macro conformance service."""

import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Final

from models.dictionary import (
    CiodSpecification,
    ElementRequirementSpec,
    FuncGroupMacroSpec,
    MacroIncludeSpec,
    ModuleUsageSpec,
)
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence as DicomSequence

from gosmart_dck.core.exceptions import DictionaryServiceError
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import normalize_dicom_tag
from gosmart_dck.model.validation import (
    ComplianceStatus,
    ConditionEval,
    ConditionType,
    ContainerType,
    IodAssessment,
)
from gosmart_dck.service.condition_service import ConditionEvaluatorService
from gosmart_dck.service.dictionary_protocol import DictionaryClient

logger = get_logger(__name__)

_HEX_OR_WILDCARD_TAG: Final[re.Pattern[str]] = re.compile(r"^[0-9A-FX]{8}$")
_SHARED_FG_TAG: Final[int] = 0x52009229
_PER_FRAME_FG_TAG: Final[int] = 0x52009230


def strip_container_prefix(path: str, container_id: str | None = None) -> tuple[str, ...]:
    """Normalize an ElementRequirementSpec.path into 8-char uppercase hex/wildcard tag segments.

    Handles both Dictionary Service paths like 'patient:00100024:00400032' and bare paths like '00080060'.
    """
    raw_segments = [seg.strip() for seg in path.split(":") if seg.strip()]
    if not raw_segments:
        return ()

    first = raw_segments[0]
    first_norm = normalize_dicom_tag(first)
    if container_id and first.lower() == container_id.strip().lower():
        raw_segments = raw_segments[1:]
    elif not _HEX_OR_WILDCARD_TAG.match(first_norm):
        raw_segments = raw_segments[1:]

    normalized: list[str] = []
    for seg in raw_segments:
        cleaned = normalize_dicom_tag(seg)
        if _HEX_OR_WILDCARD_TAG.match(cleaned):
            normalized.append(cleaned)
    return tuple(normalized)


def matches_tag_pattern(pattern_hex: str, concrete_tag_int: int) -> bool:
    """Return True if an 8-char hex or 'X'-wildcard pattern matches concrete_tag_int."""
    concrete_hex = f"{concrete_tag_int:08X}"
    if "X" not in pattern_hex:
        return pattern_hex == concrete_hex
    if len(pattern_hex) != 8:
        return False
    return all(p == "X" or p == c for p, c in zip(pattern_hex, concrete_hex, strict=True))


class IodValidatorService:
    """Validates SOP Class -> CIOD Modules and Macros via DictionaryClient (REQ-FUN-002, REQ-FUN-003)."""

    def __init__(
        self,
        dictionary_client: DictionaryClient,
        condition_evaluator: ConditionEvaluatorService | None = None,
    ) -> None:
        self._dictionary_client = dictionary_client
        self._condition_evaluator = condition_evaluator or ConditionEvaluatorService()

    def validate(
        self,
        dataset: Dataset,
        *,
        run_id: str,
        file_name: str = "",
    ) -> tuple[CiodSpecification | None, tuple[IodAssessment, ...]]:
        """Resolve SOPClassUID to its CIOD and evaluate all Modules, Functional Group Macros, and Nested Macros."""
        instance_uid = str(getattr(dataset, "SOPInstanceUID", "") or "").strip() or "unknown"
        series_uid = str(getattr(dataset, "SeriesInstanceUID", "") or "").strip()
        sop_class_uid = str(getattr(dataset, "SOPClassUID", "") or "").strip()

        if not sop_class_uid:
            raw_meta_sop = str(getattr(getattr(dataset, "file_meta", None), "MediaStorageSOPClassUID", "") or "")
            sop_class_uid = raw_meta_sop.strip()

        if not sop_class_uid:
            return (
                None,
                (
                    IodAssessment(
                        run_id=run_id,
                        instance_uid=instance_uid,
                        series_uid=series_uid,
                        file_name=file_name,
                        sop_class_uid="",
                        ciod_name="UNKNOWN",
                        information_entity="SOPCommon",
                        container_type=ContainerType.MODULE,
                        container_name="SOP Common",
                        usage="M",
                        present=False,
                        compliance_status=ComplianceStatus.FAIL,
                        finding_detail="Dataset is missing (0008,0016) SOPClassUID; cannot resolve Composite IOD.",
                    ),
                ),
            )

        try:
            ciod = self._dictionary_client.get_ciod_specification(sop_class_uid)
        except DictionaryServiceError as exc:
            logger.warning("iod_dictionary_unavailable", sop_class_uid=sop_class_uid, error=str(exc))
            return (
                None,
                (
                    IodAssessment(
                        run_id=run_id,
                        instance_uid=instance_uid,
                        series_uid=series_uid,
                        file_name=file_name,
                        sop_class_uid=sop_class_uid,
                        ciod_name="DICTIONARY_UNAVAILABLE",
                        information_entity="CIOD",
                        container_type=ContainerType.MODULE,
                        container_name="CIOD Lookup",
                        usage="M",
                        present=True,
                        compliance_status=ComplianceStatus.WARN,
                        finding_detail=f"GoSmart Dictionary Service unavailable during CIOD resolution: {exc}",
                    ),
                ),
            )

        if ciod is None:
            return (
                None,
                (
                    IodAssessment(
                        run_id=run_id,
                        instance_uid=instance_uid,
                        series_uid=series_uid,
                        file_name=file_name,
                        sop_class_uid=sop_class_uid,
                        ciod_name="UNRECOGNIZED_SOP_CLASS",
                        information_entity="CIOD",
                        container_type=ContainerType.MODULE,
                        container_name="SOP Class Lookup",
                        usage="M",
                        present=False,
                        compliance_status=ComplianceStatus.FAIL,
                        finding_detail=(
                            f"SOPClassUID '{sop_class_uid}' was not found in the GoSmart Dictionary Service."
                        ),
                    ),
                ),
            )

        rows: list[IodAssessment] = []
        if ciod.is_retired:
            rows.append(
                IodAssessment(
                    run_id=run_id,
                    instance_uid=instance_uid,
                    series_uid=series_uid,
                    file_name=file_name,
                    sop_class_uid=sop_class_uid,
                    ciod_name=ciod.ciod_name,
                    information_entity="CIOD",
                    container_type=ContainerType.MODULE,
                    container_name=ciod.ciod_name,
                    usage="M",
                    present=True,
                    compliance_status=ComplianceStatus.WARN,
                    finding_detail=f"SOPClassUID '{sop_class_uid}' ({ciod.ciod_name}) is retired in DICOM.",
                )
            )

        container_ids = tuple(
            dict.fromkeys([mod.module_id for mod in ciod.modules] + [fg.macro_id for fg in ciod.func_group_macros])
        )
        if len(container_ids) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(container_ids))) as pool:
                list(pool.map(self._safe_get_container_elements, container_ids))

        seen_nested_macros: set[tuple[str, str]] = set()
        for mod in ciod.modules:
            mod_row, nested_macros = self._evaluate_module(
                dataset=dataset,
                ciod=ciod,
                mod=mod,
                run_id=run_id,
                instance_uid=instance_uid,
                series_uid=series_uid,
                file_name=file_name,
            )
            rows.append(mod_row)
            for macro_spec in nested_macros:
                dedup_key = (mod.module_id, macro_spec.macro_id)
                if dedup_key in seen_nested_macros:
                    continue
                seen_nested_macros.add(dedup_key)
                rows.append(
                    self._evaluate_nested_macro(
                        dataset=dataset,
                        ciod=ciod,
                        parent_ie=mod.information_entity,
                        macro=macro_spec,
                        run_id=run_id,
                        instance_uid=instance_uid,
                        series_uid=series_uid,
                        file_name=file_name,
                    )
                )

        fg_datasets = self._collect_functional_group_items(dataset)
        for fg_macro in ciod.func_group_macros:
            rows.append(
                self._evaluate_func_group_macro(
                    dataset=dataset,
                    fg_datasets=fg_datasets,
                    ciod=ciod,
                    fg_macro=fg_macro,
                    run_id=run_id,
                    instance_uid=instance_uid,
                    series_uid=series_uid,
                    file_name=file_name,
                )
            )

        return ciod, tuple(rows)

    def _safe_get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        try:
            return self._dictionary_client.get_container_elements(container_id)
        except DictionaryServiceError as exc:
            logger.warning("container_elements_unavailable", container_id=container_id, error=str(exc))
            return ()

    def _evaluate_module(
        self,
        *,
        dataset: Dataset,
        ciod: CiodSpecification,
        mod: ModuleUsageSpec,
        run_id: str,
        instance_uid: str,
        series_uid: str,
        file_name: str,
    ) -> tuple[IodAssessment, tuple[MacroIncludeSpec, ...]]:
        specs = self._safe_get_container_elements(mod.module_id)
        nested_macros = tuple(macro for spec in specs for macro in spec.nested_macros)
        present, missing_required = self._inspect_container_presence(
            targets=(dataset,),
            container_id=mod.module_id,
            specs=specs,
        )

        usage_code = mod.usage.spec.strip().upper() or "U"
        cond_type, cond_eval = self._evaluate_container_condition(
            dataset=dataset,
            usage_code=usage_code,
            structured_condition=mod.structured_condition,
            conditional_statement=mod.conditional_statement,
        )
        status, detail = self._classify_container_outcome(
            container_label=f"Module '{mod.module_name}'",
            usage_code=usage_code,
            cond_eval=cond_eval,
            present=present,
            has_specs=bool(specs),
            missing_required=missing_required,
        )

        return (
            IodAssessment(
                run_id=run_id,
                instance_uid=instance_uid,
                series_uid=series_uid,
                file_name=file_name,
                sop_class_uid=ciod.sop_class_uid,
                ciod_name=ciod.ciod_name,
                information_entity=mod.information_entity,
                container_type=ContainerType.MODULE,
                container_name=mod.module_name,
                usage=usage_code,
                condition_type=cond_type,
                condition_statement=mod.conditional_statement,
                condition_eval=cond_eval,
                present=present,
                compliance_status=status,
                finding_detail=detail,
            ),
            nested_macros,
        )

    def _evaluate_nested_macro(
        self,
        *,
        dataset: Dataset,
        ciod: CiodSpecification,
        parent_ie: str,
        macro: MacroIncludeSpec,
        run_id: str,
        instance_uid: str,
        series_uid: str,
        file_name: str,
    ) -> IodAssessment:
        specs = self._safe_get_container_elements(macro.macro_id)
        present, missing_required = self._inspect_container_presence(
            targets=(dataset,),
            container_id=macro.macro_id,
            specs=specs,
        )
        usage_code = macro.usage.spec.strip().upper() or "M"
        cond_type, cond_eval = self._evaluate_container_condition(
            dataset=dataset,
            usage_code=usage_code,
            structured_condition=macro.structured_condition,
            conditional_statement=macro.conditional_statement,
        )
        status, detail = self._classify_container_outcome(
            container_label=f"Macro '{macro.macro_name}'",
            usage_code=usage_code,
            cond_eval=cond_eval,
            present=present,
            has_specs=bool(specs),
            missing_required=missing_required,
        )
        return IodAssessment(
            run_id=run_id,
            instance_uid=instance_uid,
            series_uid=series_uid,
            file_name=file_name,
            sop_class_uid=ciod.sop_class_uid,
            ciod_name=ciod.ciod_name,
            information_entity=parent_ie,
            container_type=ContainerType.MACRO,
            container_name=macro.macro_name,
            usage=usage_code,
            condition_type=cond_type,
            condition_statement=macro.conditional_statement,
            condition_eval=cond_eval,
            present=present,
            compliance_status=status,
            finding_detail=detail,
        )

    def _evaluate_func_group_macro(
        self,
        *,
        dataset: Dataset,
        fg_datasets: Sequence[Dataset],
        ciod: CiodSpecification,
        fg_macro: FuncGroupMacroSpec,
        run_id: str,
        instance_uid: str,
        series_uid: str,
        file_name: str,
    ) -> IodAssessment:
        specs = self._safe_get_container_elements(fg_macro.macro_id)
        targets: Sequence[Dataset] = fg_datasets if fg_datasets else (dataset,)
        present, missing_required = self._inspect_container_presence(
            targets=targets,
            container_id=fg_macro.macro_id,
            specs=specs,
        )
        usage_code = fg_macro.usage.spec.strip().upper() or "C"
        cond_type, cond_eval = self._evaluate_container_condition(
            dataset=dataset,
            usage_code=usage_code,
            structured_condition=fg_macro.structured_condition,
            conditional_statement=fg_macro.conditional_statement,
        )
        status, detail = self._classify_container_outcome(
            container_label=f"Functional Group Macro '{fg_macro.macro_name}'",
            usage_code=usage_code,
            cond_eval=cond_eval,
            present=present,
            has_specs=bool(specs),
            missing_required=missing_required if fg_datasets else len(specs),
        )
        return IodAssessment(
            run_id=run_id,
            instance_uid=instance_uid,
            series_uid=series_uid,
            file_name=file_name,
            sop_class_uid=ciod.sop_class_uid,
            ciod_name=ciod.ciod_name,
            information_entity=fg_macro.scope or "FunctionalGroup",
            container_type=ContainerType.FUNC_GROUP_MACRO,
            container_name=fg_macro.macro_name,
            usage=usage_code,
            condition_type=cond_type,
            condition_statement=fg_macro.conditional_statement,
            condition_eval=cond_eval,
            present=present,
            compliance_status=status,
            finding_detail=detail,
        )

    def _evaluate_container_condition(
        self,
        *,
        dataset: Dataset,
        usage_code: str,
        structured_condition: object,
        conditional_statement: str | None,
    ) -> tuple[ConditionType, ConditionEval]:
        if usage_code != "C":
            return ConditionType.NONE, ConditionEval.NA
        cond_type, cond_eval = self._condition_evaluator.evaluate(
            dataset,
            structured_condition=structured_condition,  # type: ignore[arg-type]
            conditional_statement=conditional_statement,
        )
        if cond_type == ConditionType.NONE:
            return ConditionType.PROSE, ConditionEval.CONDITIONAL_UNVERIFIED
        return cond_type, cond_eval

    @staticmethod
    def _inspect_container_presence(
        *,
        targets: Sequence[Dataset],
        container_id: str,
        specs: Sequence[ElementRequirementSpec],
    ) -> tuple[bool, int]:
        """Return (any_top_level_tag_present, missing_mandatory_top_level_count)."""
        if not specs:
            return True, 0

        top_specs: list[tuple[str, ElementRequirementSpec]] = []
        seen_top_tags: set[str] = set()
        for spec in specs:
            segments = strip_container_prefix(spec.path, container_id)
            if len(segments) != 1:
                continue
            tag_pat = segments[0]
            if tag_pat in seen_top_tags:
                continue
            seen_top_tags.add(tag_pat)
            top_specs.append((tag_pat, spec))

        if not top_specs:
            # Fallback if container only defines nested paths: check first segment of each path
            for spec in specs:
                segments = strip_container_prefix(spec.path, container_id)
                if segments and segments[0] not in seen_top_tags:
                    seen_top_tags.add(segments[0])
                    top_specs.append((segments[0], spec))

        any_present = False
        missing_required = 0
        for tag_pat, spec in top_specs:
            matched_in_target = any(any(matches_tag_pattern(tag_pat, int(tag)) for tag in ds.keys()) for ds in targets)
            if matched_in_target:
                any_present = True
            elif spec.requirement_type.spec in ("1", "2"):
                missing_required += 1

        return any_present, missing_required

    @staticmethod
    def _classify_container_outcome(
        *,
        container_label: str,
        usage_code: str,
        cond_eval: ConditionEval,
        present: bool,
        has_specs: bool,
        missing_required: int,
    ) -> tuple[ComplianceStatus, str]:
        if not has_specs:
            return ComplianceStatus.PASS, f"{container_label} evaluated (no container element rules returned)."

        if usage_code == "M":
            if missing_required > 0:
                return (
                    ComplianceStatus.FAIL,
                    f"Mandatory {container_label} is missing {missing_required} required Type 1/2 attribute(s).",
                )
            return ComplianceStatus.PASS, ""

        if usage_code == "C":
            if cond_eval == ConditionEval.MET:
                if missing_required > 0 or not present:
                    return (
                        ComplianceStatus.FAIL,
                        f"Conditional {container_label} condition is MET, "
                        f"but {missing_required or 1} required attribute(s) are absent.",
                    )
                return ComplianceStatus.PASS, f"Conditional {container_label} condition is MET and present."
            if cond_eval == ConditionEval.NOT_MET:
                return ComplianceStatus.PASS, f"Conditional {container_label} condition is NOT_MET."
            presence_note = "present" if present else "not present"
            return (
                ComplianceStatus.CONDITIONAL_UNVERIFIED,
                f"Conditional {container_label} has prose-only condition (MANUAL_REVIEW); attributes {presence_note}.",
            )

        # User Optional ("U")
        if present and missing_required > 0:
            return (
                ComplianceStatus.FAIL,
                f"Optional {container_label} is partially populated and missing "
                f"{missing_required} required Type 1/2 attribute(s).",
            )
        return ComplianceStatus.PASS, ""

    @staticmethod
    def _collect_functional_group_items(dataset: Dataset) -> tuple[Dataset, ...]:
        items: list[Dataset] = []
        for fg_tag in (_SHARED_FG_TAG, _PER_FRAME_FG_TAG):
            if fg_tag in dataset:
                elem = dataset[fg_tag]
                if elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
                    items.extend(item for item in elem.value if isinstance(item, Dataset))
        return tuple(items)
