"""Asynchronous batch validation job coordinator and state tracker (REQ-FUN-013, REQ-PERF-003)."""

from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from uuid import uuid4

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.job import BatchJobState, JobStatus
from gosmart_dck.model.validation import ValidationOptions
from gosmart_dck.service.compliance_service import ComplianceValidator

logger = get_logger(__name__)


class BatchJobService:
    """Coordinates asynchronous local directory/series validation jobs and tracks job progress."""

    def __init__(self, validator: ComplianceValidator, *, max_workers: int = 2) -> None:
        self._validator = validator
        self._lock = RLock()
        self._jobs: dict[str, BatchJobState] = {}
        self._futures: dict[str, Future[None]] = {}
        self._executor = ThreadPoolExecutor(max_workers=max(1, max_workers), thread_name_prefix="gosmart-dck-batch")

    def submit_batch_job(
        self,
        sources: Path | Sequence[Path],
        options: ValidationOptions | None = None,
    ) -> BatchJobState:
        """Schedule a background batch validation job and return its initial tracked state."""
        opts = options or ValidationOptions()
        job_id = uuid4().hex
        run_id = (opts.run_id or "").strip() or uuid4().hex
        effective_opts = opts.model_copy(update={"run_id": run_id})
        discovered = self._validator._discover_paths(sources, recursive=effective_opts.recursive)
        now = datetime.now(UTC)

        initial = BatchJobState(
            job_id=job_id,
            run_id=run_id,
            status=JobStatus.PENDING,
            total_instances=len(discovered),
            processed_instances=0,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._jobs[job_id] = initial
            future = self._executor.submit(self._execute_job, job_id, discovered, effective_opts)
            self._futures[job_id] = future
        return initial

    def wait_for_job(self, job_id: str, *, timeout: float | None = 10.0) -> BatchJobState | None:
        """Wait for a scheduled background batch job to complete and return its terminal BatchJobState."""
        with self._lock:
            future = self._futures.get(job_id)
        if future is not None:
            future.result(timeout=timeout)
        return self.get_job_state(job_id)

    def _execute_job(
        self,
        job_id: str,
        paths: tuple[Path, ...],
        options: ValidationOptions,
    ) -> None:
        self._update_state(job_id, status=JobStatus.RUNNING)
        try:
            result = self._validator.validate_batch(paths, options)
            self._update_state(
                job_id,
                status=JobStatus.COMPLETED,
                completed_at=datetime.now(UTC),
                processed_instances=len(paths),
                quality_gate_summary=result.quality_gate_summary,
                result=result,
            )
        except Exception as exc:  # pragma: no cover - defensive background job guard
            logger.error("batch_job_failed", job_id=job_id, error_type=type(exc).__name__)
            self._update_state(
                job_id,
                status=JobStatus.FAILED,
                completed_at=datetime.now(UTC),
                error_message=f"{type(exc).__name__}: {exc}",
            )

    def _update_state(self, job_id: str, **updates: object) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                return
            updates["updated_at"] = datetime.now(UTC)
            self._jobs[job_id] = current.model_copy(update=updates)

    def get_job_state(self, job_id: str) -> BatchJobState | None:
        """Return the latest immutable BatchJobState snapshot for job_id, or None if unknown."""
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> tuple[BatchJobState, ...]:
        """Return an immutable tuple of all tracked batch job snapshots."""
        with self._lock:
            return tuple(self._jobs.values())
