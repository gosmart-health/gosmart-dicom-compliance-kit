"""Deterministic structured condition evaluator with prose-only fallback (REQ-FUN-004)."""

from pydicom.dataset import Dataset

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.dictionary import ConditionExpr
from gosmart_dck.model.validation import ConditionEval, ConditionType

logger = get_logger(__name__)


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
        raise NotImplementedError("ConditionEvaluatorService.evaluate is not yet implemented.")
