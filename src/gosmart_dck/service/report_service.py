"""CSV compliance report renderer, atomic writer, and TTL-managed local report store (REQ-FUN-012, REQ-FUN-014)."""

import csv
import io
import os
import re
import shutil
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import ReportNotFoundError
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import PhiRedactor
from gosmart_dck.model.pixel import DecodeStatus, FrameAssessment, GateStatus
from gosmart_dck.model.storage import CsvReportStreams
from gosmart_dck.model.validation import (
    ComplianceStatus,
    ElementAssessment,
    FileValidationResult,
    InstanceCsvPaths,
    InstanceStatus,
    IodAssessment,
    ReportArtifactPaths,
)

logger = get_logger(__name__)

_SAFE_RUN_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_UNSAFE_STEM_CHARS_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")

IOD_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "run_id",
    "instance_uid",
    "series_uid",
    "file_name",
    "sop_class_uid",
    "ciod_name",
    "information_entity",
    "container_type",
    "container_name",
    "usage",
    "condition_type",
    "condition_statement",
    "condition_eval",
    "present",
    "compliance_status",
    "finding_detail",
)

ELEMENT_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "run_id",
    "instance_uid",
    "module_or_macro",
    "attribute_path",
    "tag",
    "keyword",
    "is_private",
    "requirement_type",
    "condition_eval",
    "present",
    "expected_vr",
    "actual_vr",
    "expected_vm",
    "actual_vm",
    "value_byte_length",
    "display_value",
    "phi_redacted",
    "compliance_status",
    "error_codes",
    "finding_detail",
)

PIXEL_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "run_id",
    "instance_uid",
    "series_uid",
    "modality",
    "transfer_syntax_uid",
    "frame_index",
    "rows",
    "columns",
    "samples_per_pixel",
    "bits_allocated",
    "bits_stored",
    "photometric_interpretation",
    "decode_status",
    "gate_status",
    "series_context_note",
    "defect_codes",
    "lag1_corr",
    "msb_entropy",
    "shift_ratio",
    "row_shift_px",
    "rg_corr",
    "period3_spike",
    "neon_green_frac",
    "teal_bg_frac",
    "blue_to_red_ratio",
    "remediation_hint",
)

_REPORT_TYPE_TO_FILENAME: Final[dict[str, str]] = {
    "iod": "iod_compliance.csv",
    "iod_csv": "iod_compliance.csv",
    "element": "element_compliance.csv",
    "elements": "element_compliance.csv",
    "element_csv": "element_compliance.csv",
    "pixel": "pixel_compliance.csv",
    "pixels": "pixel_compliance.csv",
    "pixel_csv": "pixel_compliance.csv",
}


def _fmt_bool(val: bool) -> str:
    return "true" if val else "false"


def _fmt_opt(val: object) -> str:
    return "" if val is None else str(val)


def _validate_safe_run_id(run_id: str) -> str:
    cleaned = run_id.strip()
    if not _SAFE_RUN_ID_PATTERN.match(cleaned) or ".." in cleaned:
        raise ReportNotFoundError(f"Invalid report run_id '{run_id}'.")
    return cleaned


def classify_file_status(result: FileValidationResult) -> InstanceStatus:
    """Classify a validated DICOM file into short status 'ok', 'warn', or 'error'.

    Rules:
    - ``error``: any Part-10 FAIL finding (or invalid Part-10 with no findings), any IOD FAIL,
      any Element FAIL, or any Frame DECODE_FAILURE / BAD gate status.
    - ``warn``: no error, and any Part-10 WARN finding, any IOD WARN, any Element WARN,
      any Frame SUSPECT gate status, or any top-level warning.
    - ``ok``: otherwise (``CONDITIONAL_UNVERIFIED`` remains informational and does not elevate ``ok``).
    """
    part10_fail = any(f.severity == ComplianceStatus.FAIL for f in result.part10.findings) or (
        not result.part10.valid and not result.part10.findings
    )
    iod_fail = any(row.compliance_status == ComplianceStatus.FAIL for row in result.iod_assessments)
    elem_fail = any(row.compliance_status == ComplianceStatus.FAIL for row in result.element_assessments)
    pixel_fail = any(
        row.decode_status == DecodeStatus.ERROR or row.gate_status == GateStatus.BAD for row in result.frame_assessments
    )
    if part10_fail or iod_fail or elem_fail or pixel_fail:
        return InstanceStatus.ERROR

    part10_warn = any(f.severity == ComplianceStatus.WARN for f in result.part10.findings)
    iod_warn = any(row.compliance_status == ComplianceStatus.WARN for row in result.iod_assessments)
    elem_warn = any(row.compliance_status == ComplianceStatus.WARN for row in result.element_assessments)
    pixel_warn = any(row.gate_status == GateStatus.SUSPECT for row in result.frame_assessments)
    if part10_warn or iod_warn or elem_warn or pixel_warn or bool(result.warnings):
        return InstanceStatus.WARN

    return InstanceStatus.OK


def sanitize_filename_stem(raw_stem: str, *, fallback: str = "unknown") -> str:
    """Sanitize a SOP Instance UID or file stem into a portable, path-safe filename prefix."""
    cleaned = _UNSAFE_STEM_CHARS_PATTERN.sub("_", raw_stem.strip())
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    cleaned = cleaned.strip("._")
    if not cleaned:
        return fallback
    return cleaned[:128]


class CsvReportWriterService:
    """Renders RFC 4180 UTF-8 inline CSV report streams and atomically exports optional local CSV files."""

    def __init__(
        self,
        settings: Settings | None = None,
        phi_redactor: PhiRedactor | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._phi_redactor = phi_redactor or PhiRedactor(enabled=self._settings.REDACT_PHI)

    def render_csv_streams(
        self,
        *,
        run_id: str,
        iod_assessments: Sequence[IodAssessment],
        element_assessments: Sequence[ElementAssessment],
        frame_assessments: Sequence[FrameAssessment],
        redact_phi: bool | None = None,
    ) -> CsvReportStreams:
        """Render iod_csv, element_csv, and pixel_csv in memory as UTF-8 RFC 4180 strings."""
        should_redact = self._settings.REDACT_PHI if redact_phi is None else redact_phi
        redactor = PhiRedactor(enabled=should_redact, extra_tags=self._phi_redactor.extra_tags)

        return CsvReportStreams(
            iod_csv=self._render_iod_csv(iod_assessments),
            element_csv=self._render_element_csv(element_assessments, redactor=redactor),
            pixel_csv=self._render_pixel_csv(run_id=run_id, frame_assessments=frame_assessments),
        )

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
        safe_id = _validate_safe_run_id(run_id)
        streams = self.render_csv_streams(
            run_id=safe_id,
            iod_assessments=iod_assessments,
            element_assessments=element_assessments,
            frame_assessments=frame_assessments,
            redact_phi=redact_phi,
        )

        report_root = Path(self._settings.REPORT_DIR).expanduser().resolve()
        run_dir = report_root / safe_id
        run_dir.mkdir(parents=True, exist_ok=True)

        iod_path = run_dir / "iod_compliance.csv"
        elem_path = run_dir / "element_compliance.csv"
        pix_path = run_dir / "pixel_compliance.csv"

        self._atomic_write_text(iod_path, streams.iod_csv or "")
        self._atomic_write_text(elem_path, streams.element_csv or "")
        self._atomic_write_text(pix_path, streams.pixel_csv or "")

        return ReportArtifactPaths(
            report_dir=run_dir,
            iod_csv_path=iod_path,
            element_csv_path=elem_path,
            pixel_csv_path=pix_path,
        )

    def write_instance_reports(
        self,
        result: FileValidationResult,
        *,
        output_dir: Path,
        status: InstanceStatus | None = None,
        used_stems: set[str] | None = None,
    ) -> InstanceCsvPaths:
        """Atomically write `{sop_uid}.{status}.{iod,element,pixel}.csv` files into ``output_dir``."""
        resolved_status = status or classify_file_status(result)
        raw_identifier = (
            result.sop_instance_uid.strip()
            or (result.part10.media_storage_sop_instance_uid or "").strip()
            or (Path(result.file_name).stem if result.file_name else "")
        )
        base_stem = sanitize_filename_stem(raw_identifier, fallback="unknown")
        stem = base_stem
        if used_stems is not None:
            counter = 2
            while stem in used_stems:
                stem = f"{base_stem}__{counter}"
                counter += 1
            used_stems.add(stem)

        streams = result.csv_streams
        if streams.iod_csv is None or streams.element_csv is None or streams.pixel_csv is None:
            rendered = self.render_csv_streams(
                run_id=result.run_id,
                iod_assessments=result.iod_assessments,
                element_assessments=result.element_assessments,
                frame_assessments=result.frame_assessments,
                redact_phi=result.phi_redacted,
            )
            iod_text = rendered.iod_csv or ""
            elem_text = rendered.element_csv or ""
            pix_text = rendered.pixel_csv or ""
        else:
            iod_text = streams.iod_csv
            elem_text = streams.element_csv
            pix_text = streams.pixel_csv

        target_dir = output_dir.expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

        prefix = f"{stem}.{resolved_status.value}"
        iod_path = target_dir / f"{prefix}.iod.csv"
        elem_path = target_dir / f"{prefix}.element.csv"
        pix_path = target_dir / f"{prefix}.pixel.csv"

        self._atomic_write_text(iod_path, iod_text)
        self._atomic_write_text(elem_path, elem_text)
        self._atomic_write_text(pix_path, pix_text)

        return InstanceCsvPaths(
            sop_instance_uid=result.sop_instance_uid.strip(),
            file_stem=stem,
            status=resolved_status,
            iod_csv_path=iod_path,
            element_csv_path=elem_path,
            pixel_csv_path=pix_path,
        )

    @staticmethod
    def _render_iod_csv(rows: Sequence[IodAssessment]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(IOD_CSV_COLUMNS)
        for row in rows:
            writer.writerow(
                [
                    row.run_id,
                    row.instance_uid,
                    row.series_uid,
                    row.file_name,
                    row.sop_class_uid,
                    row.ciod_name,
                    row.information_entity,
                    row.container_type.value,
                    row.container_name,
                    row.usage,
                    row.condition_type.value,
                    _fmt_opt(row.condition_statement),
                    row.condition_eval.value,
                    _fmt_bool(row.present),
                    row.compliance_status.value,
                    row.finding_detail,
                ]
            )
        return buf.getvalue()

    @staticmethod
    def _render_element_csv(rows: Sequence[ElementAssessment], *, redactor: PhiRedactor) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(ELEMENT_CSV_COLUMNS)
        for row in rows:
            display_val = row.display_value
            phi_redacted = row.phi_redacted
            if redactor.enabled and not phi_redacted:
                display_val, extra_redacted = redactor.redact_value(
                    display_val,
                    tag=row.tag,
                    vr=row.actual_vr or row.expected_vr,
                )
                phi_redacted = phi_redacted or extra_redacted

            writer.writerow(
                [
                    row.run_id,
                    row.instance_uid,
                    row.module_or_macro,
                    row.attribute_path,
                    row.tag,
                    row.keyword,
                    _fmt_bool(row.is_private),
                    row.requirement_type.value,
                    row.condition_eval.value,
                    _fmt_bool(row.present),
                    row.expected_vr,
                    row.actual_vr,
                    row.expected_vm,
                    _fmt_opt(row.actual_vm),
                    _fmt_opt(row.value_byte_length),
                    _fmt_opt(display_val),
                    _fmt_bool(phi_redacted),
                    row.compliance_status.value,
                    ";".join(row.error_codes),
                    row.finding_detail,
                ]
            )
        return buf.getvalue()

    @staticmethod
    def _render_pixel_csv(*, run_id: str, frame_assessments: Sequence[FrameAssessment]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(PIXEL_CSV_COLUMNS)
        for row in frame_assessments:
            m = row.metrics
            writer.writerow(
                [
                    run_id,
                    row.instance_uid,
                    row.series_uid,
                    row.modality,
                    row.transfer_syntax_uid,
                    row.frame_index,
                    row.rows,
                    row.columns,
                    row.samples_per_pixel,
                    row.bits_allocated,
                    _fmt_opt(row.bits_stored),
                    row.photometric_interpretation,
                    row.decode_status.value,
                    row.gate_status.value,
                    _fmt_opt(row.series_context_note),
                    ";".join(code.value for code in row.defect_codes),
                    _fmt_opt(m.lag1_corr),
                    _fmt_opt(m.msb_entropy),
                    _fmt_opt(m.shift_ratio),
                    _fmt_opt(m.row_shift_px),
                    _fmt_opt(m.rg_corr),
                    _fmt_opt(m.period3_spike),
                    _fmt_opt(m.neon_green_frac),
                    _fmt_opt(m.teal_bg_frac),
                    _fmt_opt(m.blue_to_red_ratio),
                    _fmt_opt(row.remediation_hint),
                ]
            )
        return buf.getvalue()

    @staticmethod
    def _atomic_write_text(target_path: Path, content: str) -> None:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", dir=str(target_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
            os.replace(tmp_name, target_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise


class TtlReportStoreService:
    """Manages optional local CSV report lookup, on-demand deletion, and TTL-based expiration sweeps."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _report_root(self) -> Path:
        return Path(self._settings.REPORT_DIR).expanduser().resolve()

    def resolve_report_path(self, run_id: str, report_type: str) -> Path:
        """Resolve a report CSV path ('iod', 'elements', or 'pixels') for run_id."""
        safe_id = _validate_safe_run_id(run_id)
        filename = _REPORT_TYPE_TO_FILENAME.get(report_type.strip().lower())
        if filename is None:
            raise ReportNotFoundError(f"Unsupported report_type '{report_type}'.")

        root = self._report_root()
        candidate = (root / safe_id / filename).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise ReportNotFoundError(f"Report '{report_type}' for run_id '{safe_id}' was not found.")
        return candidate

    def delete_run_reports(self, run_id: str) -> bool:
        """Delete the local report directory for run_id immediately; return True if deleted."""
        safe_id = _validate_safe_run_id(run_id)
        root = self._report_root()
        target_dir = (root / safe_id).resolve()
        if not target_dir.is_relative_to(root) or not target_dir.is_dir():
            return False
        shutil.rmtree(target_dir)
        return True

    def purge_expired_reports(self, *, now_epoch: float | None = None) -> int:
        """Purge report folders older than REPORT_TTL_SEC and return the count removed."""
        root = self._report_root()
        if not root.is_dir():
            return 0

        cutoff = (time.time() if now_epoch is None else now_epoch) - float(self._settings.REPORT_TTL_SEC)
        removed = 0
        for child in root.iterdir():
            if not child.is_dir():
                continue
            try:
                if child.stat().st_mtime <= cutoff:
                    shutil.rmtree(child)
                    removed += 1
            except OSError:
                continue
        return removed
