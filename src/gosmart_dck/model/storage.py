"""Immutable tracking structures and inline CSV result DTOs for ingested DICOM resources."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from pydicom.dataset import Dataset

from gosmart_dck.model.validation import ValidationOptions


class ResourceSourceKind(StrEnum):
    """Origin channel for an ingested DICOM validation item."""

    MULTIPART = "MULTIPART"
    LOCAL_FILE = "LOCAL_FILE"
    REMOTE_URI = "REMOTE_URI"


class ResourceAnalysisStatus(StrEnum):
    """Lifecycle status for an individual tracked DICOM dataset and its analysis results."""

    INGESTED = "INGESTED"
    ANALYZING = "ANALYZING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PURGED = "PURGED"


class RunOverallStatus(StrEnum):
    """Aggregated status across all items submitted under a single validation run_id."""

    INGESTED = "INGESTED"
    ANALYZING = "ANALYZING"
    COMPLETED = "COMPLETED"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    FAILED = "FAILED"
    PURGED = "PURGED"


class CsvReportStreams(BaseModel):
    """Inline UTF-8 RFC 4180 CSV compliance report strings (avoiding direct local file exposure)."""

    model_config = ConfigDict(frozen=True)

    iod_csv: str | None = None
    element_csv: str | None = None
    pixel_csv: str | None = None

    def byte_length(self) -> int:
        """Return the aggregate UTF-8 byte footprint of retained inline CSV strings."""
        total = 0
        for stream in (self.iod_csv, self.element_csv, self.pixel_csv):
            if stream is not None:
                total += len(stream.encode("utf-8"))
        return total


class ValidationResourceResult(BaseModel):
    """External JSON-serializable status, diagnostics, and inline CSV report streams for one item."""

    model_config = ConfigDict(frozen=True)

    resource_id: str
    run_id: str
    source_kind: ResourceSourceKind
    source_label: str
    status: ResourceAnalysisStatus
    message: str
    warnings: tuple[str, ...] = ()
    byte_size: int = Field(default=0, ge=0)
    has_preamble: bool = False
    has_dicm_magic: bool = False
    sop_class_uid: str = ""
    sop_instance_uid: str = ""
    series_instance_uid: str = ""
    transfer_syntax_uid: str = ""
    csv_streams: CsvReportStreams = Field(default_factory=CsvReportStreams)
    created_at: datetime
    expires_at: datetime


class UriValidateRequest(BaseModel):
    """JSON request payload for URI-based validation submissions to POST /api/v1/validate."""

    model_config = ConfigDict(frozen=True)

    uris: tuple[str, ...] = Field(..., min_length=1)
    options: ValidationOptions = Field(default_factory=ValidationOptions)


class ValidateRunResponse(BaseModel):
    """Unified run response containing run_id and the list of per-item validation results."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    status: RunOverallStatus
    message: str
    total_submitted: int = Field(default=0, ge=0)
    succeeded_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    results: tuple[ValidationResourceResult, ...] = ()


@dataclass(frozen=True, slots=True)
class TrackedValidationResource:
    """Thread-safe immutable internal record tracking an in-memory pydicom Dataset and its CSV results."""

    resource_id: str
    run_id: str
    source_kind: ResourceSourceKind
    source_label: str
    status: ResourceAnalysisStatus
    message: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    warnings: tuple[str, ...] = ()
    byte_size: int = 0
    dataset: Dataset | None = None
    has_preamble: bool = False
    has_dicm_magic: bool = False
    sop_class_uid: str = ""
    sop_instance_uid: str = ""
    series_instance_uid: str = ""
    transfer_syntax_uid: str = ""
    csv_streams: CsvReportStreams = field(default_factory=CsvReportStreams)

    @property
    def is_evictable(self) -> bool:
        """Return True when the entry is not actively undergoing analysis."""
        return self.status != ResourceAnalysisStatus.ANALYZING

    def estimated_memory_bytes(self) -> int:
        """Estimate active RAM footprint across the retained Dataset and inline CSV strings."""
        dataset_bytes = max(self.byte_size, 0) if self.dataset is not None else 0
        return dataset_bytes + self.csv_streams.byte_length()

    def to_result(self) -> ValidationResourceResult:
        """Project a PHI-safe, local-path-free external response DTO."""
        return ValidationResourceResult(
            resource_id=self.resource_id,
            run_id=self.run_id,
            source_kind=self.source_kind,
            source_label=self.source_label,
            status=self.status,
            message=self.message,
            warnings=self.warnings,
            byte_size=max(self.byte_size, 0),
            has_preamble=self.has_preamble,
            has_dicm_magic=self.has_dicm_magic,
            sop_class_uid=self.sop_class_uid,
            sop_instance_uid=self.sop_instance_uid,
            series_instance_uid=self.series_instance_uid,
            transfer_syntax_uid=self.transfer_syntax_uid,
            csv_streams=self.csv_streams,
            created_at=self.created_at,
            expires_at=self.expires_at,
        )
