"""Asynchronous batch validation job coordinator and state tracker (REQ-FUN-013, REQ-PERF-003)."""

from collections.abc import Sequence
from pathlib import Path
from threading import RLock

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.job import BatchJobState
from gosmart_dck.model.validation import ValidationOptions
from gosmart_dck.service.compliance_service import ComplianceValidator

logger = get_logger(__name__)


class BatchJobService:
    """Coordinates asynchronous local directory/series validation jobs and tracks job progress."""

    def __init__(self, validator: ComplianceValidator) -> None:
        self._validator = validator
        self._lock = RLock()
        self._jobs: dict[str, BatchJobState] = {}

    def submit_batch_job(
        self,
        sources: Path | Sequence[Path],
        options: ValidationOptions | None = None,
    ) -> BatchJobState:
        """Schedule a background batch validation job and return its initial PENDING state."""
        raise NotImplementedError("BatchJobService.submit_batch_job is not yet implemented.")

    def get_job_state(self, job_id: str) -> BatchJobState | None:
        """Return the latest immutable BatchJobState snapshot for job_id, or None if unknown."""
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> tuple[BatchJobState, ...]:
        """Return an immutable tuple of all tracked batch job snapshots."""
        with self._lock:
            return tuple(self._jobs.values())
