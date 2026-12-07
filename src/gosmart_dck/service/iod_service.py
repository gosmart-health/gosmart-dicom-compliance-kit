"""Stage 2: Composite IOD, Module, Functional Group Macro, and Attribute Macro conformance service."""

from pydicom.dataset import Dataset

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.dictionary import CiodSpecification
from gosmart_dck.model.validation import IodAssessment
from gosmart_dck.service.condition_service import ConditionEvaluatorService
from gosmart_dck.service.dictionary_protocol import DictionaryClient

logger = get_logger(__name__)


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
        """Resolve SOPClassUID to its CIOD and evaluate all Modules and Functional Group Macros."""
        raise NotImplementedError("IodValidatorService.validate is not yet implemented.")
