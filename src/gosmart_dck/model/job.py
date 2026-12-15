"""Immutable domain DTOs for asynchronous batch validation job lifecycle tracking."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from gosmart_dck.model.pixel import QualityGateSummary
from gosmart_dck.model.validation import BatchValidationResult, ReportUrls


class JobStatus(StrEnum):
    """Lifecycle states for an asynchronous local batch validation job."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class BatchJobState(BaseModel):
    """Immutable snapshot of a tracked asynchronous batch validation job."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    run_id: str
    status: JobStatus = JobStatus.PENDING
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    total_instances: int = Field(default=0, ge=0)
    processed_instances: int = Field(default=0, ge=0)
    error_message: str | None = None
    quality_gate_summary: QualityGateSummary | None = None
    report_urls: ReportUrls | None = None
    result: BatchValidationResult | None = None
