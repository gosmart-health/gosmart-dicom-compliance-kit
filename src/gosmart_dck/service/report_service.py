"""CSV compliance report writer and TTL-managed local report store services (REQ-FUN-012, REQ-FUN-014)."""

from collections.abc import Sequence
from pathlib import Path

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import PhiRedactor
from gosmart_dck.model.pixel import FrameAssessment
from gosmart_dck.model.validation import ElementAssessment, IodAssessment, ReportArtifactPaths

logger = get_logger(__name__)


class CsvReportWriterService:
    """Atomically writes iod_compliance.csv, element_compliance.csv, and pixel_compliance.csv."""

    def __init__(
        self,
        settings: Settings | None = None,
        phi_redactor: PhiRedactor | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._phi_redactor = phi_redactor or PhiRedactor(enabled=self._settings.REDACT_PHI)

    def write_run_reports(
        self,
        *,
        run_id: str,
        iod_assessments: Sequence[IodAssessment],
        element_assessments: Sequence[ElementAssessment],
        frame_assessments: Sequence[FrameAssessment],
        redact_phi: bool | None = None,
    ) -> ReportArtifactPaths:
        """Write all three RFC 4180 UTF-8 CSV artifacts atomically into REPORT_DIR/{run_id}/."""
        raise NotImplementedError("CsvReportWriterService.write_run_reports is not yet implemented.")


class TtlReportStoreService:
    """Manages local CSV report lookup, on-demand deletion, and TTL-based expiration sweeps."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def resolve_report_path(self, run_id: str, report_type: str) -> Path:
        """Resolve a report CSV path ('iod', 'elements', or 'pixels') for run_id."""
        raise NotImplementedError("TtlReportStoreService.resolve_report_path is not yet implemented.")

    def delete_run_reports(self, run_id: str) -> bool:
        """Delete the local report directory for run_id immediately; return True if deleted."""
        raise NotImplementedError("TtlReportStoreService.delete_run_reports is not yet implemented.")

    def purge_expired_reports(self) -> int:
        """Purge report folders older than REPORT_TTL_SEC and return the count removed."""
        raise NotImplementedError("TtlReportStoreService.purge_expired_reports is not yet implemented.")
