"""Deterministic structured condition evaluator with prose-only fallback (REQ-FUN-004)."""

from collections.abc import Iterable
from typing import Any

from models.dictionary import ConditionExpr, ConditionOperator
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.multival import MultiValue
from pydicom.sequence import Sequence as DicomSequence

from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import normalize_dicom_tag
from gosmart_dck.model.validation import ConditionEval, ConditionType

logger = get_logger(__name__)


def extract_element_strings(elem: DataElement) -> tuple[str, ...]:
    """Extract normalized string representations of a DataElement's value(s) for condition matching."""
    if elem.is_empty:
        return ()
    val: Any = elem.value
    if isinstance(val, DicomSequence):
        return (f"SQ[{len(val)}]",) if len(val) > 0 else ()
    if isinstance(val, (bytes, bytearray, memoryview)):
        return (f"<{len(val)} bytes>",) if len(val) > 0 else ()
    if isinstance(val, (MultiValue, list, tuple)):
        items: Iterable[Any] = val
        return tuple(str(v).strip() for v in items if str(v).strip())
    rendered = str(val).strip()
    return (rendered,) if rendered else ()


def lookup_tag_element(dataset: Dataset, raw_tag: str | None) -> DataElement | None:
    """Resolve a hex tag or colon-delimited tag path (e.g. '00080008' or '00081115:00081150') in dataset."""
    if not raw_tag:
        return None
    segments = [seg.strip() for seg in raw_tag.split(":") if seg.strip()]
    if not segments:
        return None

    current_datasets: list[Dataset] = [dataset]
    for idx, seg in enumerate(segments):
        norm = normalize_dicom_tag(seg)
        if len(norm) != 8:
            return None
        try:
            tag_int = int(norm, 16)
        except ValueError:
            return None

        is_last = idx == len(segments) - 1
        next_datasets: list[Dataset] = []
        for ds in current_datasets:
            if tag_int not in ds:
                continue
            elem = ds[tag_int]
            if is_last:
                return elem
            if elem.VR == "SQ" and isinstance(elem.value, DicomSequence):
                next_datasets.extend(item for item in elem.value if isinstance(item, Dataset))
        current_datasets = next_datasets
        if not current_datasets:
            return None
    return None


class ConditionEvaluatorService:
    """Evaluates structured condition AST predicates or emits CONDITIONAL_UNVERIFIED for prose."""

    def evaluate(
        self,
        dataset: Dataset,
        *,
        structured_condition: ConditionExpr | None,
        conditional_statement: str | None,
    ) -> tuple[ConditionType, ConditionEval]:
        """Return (ConditionType, ConditionEval) without guessing prose-only truthiness."""
        if structured_condition is not None:
            matched = self._eval_expr(dataset, structured_condition)
            return ConditionType.STRUCTURED, (ConditionEval.MET if matched else ConditionEval.NOT_MET)

        if conditional_statement is not None and conditional_statement.strip():
            return ConditionType.PROSE, ConditionEval.CONDITIONAL_UNVERIFIED

        return ConditionType.NONE, ConditionEval.NA

    def _eval_expr(self, dataset: Dataset, expr: ConditionExpr) -> bool:
        op = expr.operator

        if op == ConditionOperator.AND:
            return all(self._eval_expr(dataset, child) for child in expr.children)

        if op == ConditionOperator.OR:
            return any(self._eval_expr(dataset, child) for child in expr.children)

        if op == ConditionOperator.NOT:
            if not expr.children:
                return False
            return not self._eval_expr(dataset, expr.children[0])

        elem = lookup_tag_element(dataset, expr.tag)
        if op == ConditionOperator.TAG_PRESENT:
            return elem is not None and not elem.is_empty

        if elem is None or elem.is_empty:
            return False

        values = extract_element_strings(elem)
        if not values:
            return False

        if op == ConditionOperator.TAG_EQUALS:
            target = (expr.value or "").strip()
            return any(v == target for v in values)

        if op == ConditionOperator.TAG_IN:
            allowed = {item.strip() for item in expr.values}
            if expr.value is not None:
                allowed.add(expr.value.strip())
            return any(v in allowed for v in values)

        return False
