"""Primary 4-stage pipeline orchestrator and GoSmart Graphite in-process Python SDK (REQ-INT-001)."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pydicom.dataset import Dataset

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import DictionaryServiceError, ReportNotFoundError
from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.pixel import FrameAssessment
from gosmart_dck.model.storage import CsvReportStreams, ResourceAnalysisStatus, ValidateRunResponse
from gosmart_dck.model.validation import (
    BatchValidationResult,
    ComplianceStatus,
    DiagnosticNotice,
    ElementAssessment,
    FileValidationResult,
    InlineCsvStreams,
    IodAssessment,
    Part10Assessment,
    ValidationOptions,
)
from gosmart_dck.service.dictionary_protocol import DictionaryClient
from gosmart_dck.service.dictionary_service import HttpDictionaryClient, InMemoryDictionaryCache
from gosmart_dck.service.element_service import ElementValidatorService
from gosmart_dck.service.iod_service import IodValidatorService
from gosmart_dck.service.part10_service import DicomSource, Part10ValidatorService
from gosmart_dck.service.pixel_gate_service import (
    ImageQualityGateService,
    PixelDecoderService,
    SeriesBoundaryAggregatorService,
)
from gosmart_dck.service.report_service import CsvReportWriterService
from gosmart_dck.service.storage_manager import StorageManager

logger = get_logger(__name__)


def _to_inline_streams(streams: CsvReportStreams) -> InlineCsvStreams:
    return InlineCsvStreams(
        iod_csv=streams.iod_csv,
        element_csv=streams.element_csv,
        pixel_csv=streams.pixel_csv,
    )


class ComplianceValidator:
    """In-process Python SDK and 4-stage compliance orchestrator for single files, batches, and REST runs."""

    def __init__(
        self,
        dictionary_client: DictionaryClient | None = None,
        settings: Settings | None = None,
        *,
        part10_service: Part10ValidatorService | None = None,
        iod_service: IodValidatorService | None = None,
        element_service: ElementValidatorService | None = None,
        pixel_decoder: PixelDecoderService | None = None,
        pixel_gate: ImageQualityGateService | None = None,
        series_aggregator: SeriesBoundaryAggregatorService | None = None,
        report_writer: CsvReportWriterService | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        if dictionary_client is None:
            http_client = HttpDictionaryClient(settings=self._settings)
            dictionary_client = InMemoryDictionaryCache(
                http_client,
                max_size=self._settings.DICTIONARY_CACHE_MAX_SIZE,
                ttl_sec=self._settings.DICTIONARY_CACHE_TTL_SEC,
            )
        self._dictionary_client = dictionary_client
        self._part10_service = part10_service or Part10ValidatorService()
        self._iod_service = iod_service or IodValidatorService(dictionary_client=self._dictionary_client)
        self._element_service = element_service or ElementValidatorService(
            dictionary_client=self._dictionary_client,
            patient_name_policy=self._settings.PATIENT_NAME_POLICY,
        )
        self._pixel_decoder = pixel_decoder or PixelDecoderService()
        self._pixel_gate = pixel_gate or ImageQualityGateService()
        self._series_aggregator = series_aggregator or SeriesBoundaryAggregatorService()
        self._report_writer = report_writer or CsvReportWriterService(settings=self._settings)

    def _resolve_dictionary_version(self) -> str:
        health = self._dictionary_client.get_health()
        return health.dictionary_version

    def validate_file(
        self,
        source: DicomSource,
        options: ValidationOptions | None = None,
    ) -> FileValidationResult:
        """Execute Stages 1-4 synchronously for a single DICOM Path, bytes payload, or binary stream."""
        opts = options or ValidationOptions(redact_phi=self._settings.REDACT_PHI, write_csv_reports=False)
        run_id = (opts.run_id or "").strip() or uuid4().hex
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._settings.REPORT_TTL_SEC)
        file_name = source.name if isinstance(source, Path) else ""

        dict_version = self._resolve_dictionary_version()
        part10, dataset = self._part10_service.validate(source)

        warnings_list: list[str] = []
        for finding in part10.findings:
            if finding.severity == ComplianceStatus.WARN:
                warnings_list.append(finding.detail)

        if dataset is None:
            empty_streams = self._report_writer.render_csv_streams(
                run_id=run_id,
                iod_assessments=(),
                element_assessments=(),
                frame_assessments=(),
                redact_phi=opts.redact_phi,
            )
            report_paths = (
                self._report_writer.write_run_reports(
                    run_id=run_id,
                    iod_assessments=(),
                    element_assessments=(),
                    frame_assessments=(),
                    redact_phi=opts.redact_phi,
                )
                if opts.write_csv_reports
                else None
            )
            return FileValidationResult(
                run_id=run_id,
                created_at=now,
                expires_at=expires_at if report_paths else None,
                file_name=file_name,
                dictionary_version=dict_version,
                phi_redacted=opts.redact_phi,
                warnings=tuple(warnings_list),
                part10=part10,
                csv_streams=_to_inline_streams(empty_streams),
                report_paths=report_paths,
            )

        iod_rows, elem_rows, elem_notices, frame_rows = self._evaluate_stages_2_to_4(
            dataset=dataset,
            run_id=run_id,
            file_name=file_name,
            options=opts,
        )
        summary = self._pixel_gate.summarize(frame_rows)
        streams = self._report_writer.render_csv_streams(
            run_id=run_id,
            iod_assessments=iod_rows,
            element_assessments=elem_rows,
            frame_assessments=frame_rows,
            redact_phi=opts.redact_phi,
        )
        report_paths = (
            self._report_writer.write_run_reports(
                run_id=run_id,
                iod_assessments=iod_rows,
                element_assessments=elem_rows,
                frame_assessments=frame_rows,
                redact_phi=opts.redact_phi,
            )
            if opts.write_csv_reports
            else None
        )

        return FileValidationResult(
            run_id=run_id,
            created_at=now,
            expires_at=expires_at if report_paths else None,
            file_name=file_name,
            sop_class_uid=str(getattr(dataset, "SOPClassUID", "") or "").strip(),
            sop_instance_uid=str(getattr(dataset, "SOPInstanceUID", "") or "").strip(),
            series_instance_uid=str(getattr(dataset, "SeriesInstanceUID", "") or "").strip(),
            dictionary_version=dict_version,
            phi_redacted=opts.redact_phi,
            warnings=tuple(dict.fromkeys(warnings_list)),
            info_notices=elem_notices,
            part10=part10,
            iod_assessments=iod_rows,
            element_assessments=elem_rows,
            frame_assessments=frame_rows,
            quality_gate_summary=summary,
            csv_streams=_to_inline_streams(streams),
            report_paths=report_paths,
        )

    def validate_batch(
        self,
        sources: Path | Sequence[Path],
        options: ValidationOptions | None = None,
    ) -> BatchValidationResult:
        """Execute Stages 1-4 across a local directory or explicit sequence of DICOM files."""
        opts = options or ValidationOptions(redact_phi=self._settings.REDACT_PHI, write_csv_reports=False)
        run_id = (opts.run_id or "").strip() or uuid4().hex
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._settings.REPORT_TTL_SEC)

        paths = self._discover_paths(sources, recursive=opts.recursive)
        dict_version = self._resolve_dictionary_version()
        batch_warnings: list[str] = []

        per_file_options = opts.model_copy(update={"write_csv_reports": False, "run_id": run_id})
        initial_results: list[FileValidationResult] = [self.validate_file(path, per_file_options) for path in paths]

        # Apply series-level boundary air-slice aggregation across all frames in the batch
        flat_frames: list[FrameAssessment] = []
        frame_slices: list[tuple[int, int]] = []
        for res in initial_results:
            start = len(flat_frames)
            flat_frames.extend(res.frame_assessments)
            frame_slices.append((start, len(flat_frames)))

        aggregated_frames = self._series_aggregator.aggregate(flat_frames) if flat_frames else ()

        final_file_results: list[FileValidationResult] = []
        all_iod: list[IodAssessment] = []
        all_elem: list[ElementAssessment] = []
        all_info_notices: list[DiagnosticNotice] = []

        for idx, res in enumerate(initial_results):
            start, end = frame_slices[idx]
            updated_frames = aggregated_frames[start:end]
            file_streams = self._report_writer.render_csv_streams(
                run_id=run_id,
                iod_assessments=res.iod_assessments,
                element_assessments=res.element_assessments,
                frame_assessments=updated_frames,
                redact_phi=opts.redact_phi,
            )
            updated_res = res.model_copy(
                update={
                    "frame_assessments": updated_frames,
                    "quality_gate_summary": self._pixel_gate.summarize(updated_frames),
                    "csv_streams": _to_inline_streams(file_streams),
                }
            )
            final_file_results.append(updated_res)
            all_iod.extend(updated_res.iod_assessments)
            all_elem.extend(updated_res.element_assessments)
            all_info_notices.extend(updated_res.info_notices)

        batch_streams = self._report_writer.render_csv_streams(
            run_id=run_id,
            iod_assessments=all_iod,
            element_assessments=all_elem,
            frame_assessments=aggregated_frames,
            redact_phi=opts.redact_phi,
        )
        report_paths = (
            self._report_writer.write_run_reports(
                run_id=run_id,
                iod_assessments=all_iod,
                element_assessments=all_elem,
                frame_assessments=aggregated_frames,
                redact_phi=opts.redact_phi,
            )
            if opts.write_csv_reports
            else None
        )

        part10_valid = sum(1 for r in final_file_results if r.part10.valid)
        iod_pass = sum(1 for row in all_iod if row.compliance_status == ComplianceStatus.PASS)
        iod_fail = sum(1 for row in all_iod if row.compliance_status == ComplianceStatus.FAIL)
        cond_unv = sum(1 for row in all_iod if row.compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED) + sum(
            1 for row in all_elem if row.compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED
        )
        elem_fail = sum(1 for row in all_elem if row.compliance_status == ComplianceStatus.FAIL)
        elem_warn = sum(1 for row in all_elem if row.compliance_status == ComplianceStatus.WARN)

        return BatchValidationResult(
            run_id=run_id,
            created_at=now,
            expires_at=expires_at if report_paths else None,
            dictionary_version=dict_version,
            phi_redacted=opts.redact_phi,
            warnings=tuple(batch_warnings),
            info_notices=tuple(dict.fromkeys(all_info_notices)),
            instances_evaluated=len(final_file_results),
            part10_valid_count=part10_valid,
            iod_pass_count=iod_pass,
            iod_fail_count=iod_fail,
            conditional_unverified_count=cond_unv,
            element_fail_count=elem_fail,
            element_warn_count=elem_warn,
            file_results=tuple(final_file_results),
            quality_gate_summary=self._pixel_gate.summarize(aggregated_frames),
            csv_streams=_to_inline_streams(batch_streams),
            report_paths=report_paths,
        )

    def analyze_run(
        self,
        *,
        run_id: str,
        storage_manager: StorageManager,
        options: ValidationOptions | None = None,
    ) -> ValidateRunResponse:
        """Execute Stages 1-4 across all INGESTED items in StorageManager for run_id and attach inline CSVs."""
        opts = options or ValidationOptions(redact_phi=self._settings.REDACT_PHI, write_csv_reports=False)
        items = storage_manager.get_run(run_id)
        if not items:
            raise ReportNotFoundError(f"Validation run '{run_id}' was not found in StorageManager.")

        self._resolve_dictionary_version()

        staged: list[
            tuple[
                str,
                Part10Assessment,
                tuple[IodAssessment, ...],
                tuple[ElementAssessment, ...],
                tuple[FrameAssessment, ...],
                tuple[str, ...],
            ]
        ] = []

        for item in items:
            if item.status != ResourceAnalysisStatus.INGESTED or item.dataset is None:
                continue

            storage_manager.update_analysis(
                item.resource_id,
                status=ResourceAnalysisStatus.ANALYZING,
                message="Running 4-stage DICOM compliance validation.",
            )

            try:
                part10 = self._part10_service.assess_dataset(
                    item.dataset,
                    has_preamble=item.has_preamble,
                    has_dicm_magic=item.has_dicm_magic,
                )
                iod_rows, elem_rows, _, frame_rows = self._evaluate_stages_2_to_4(
                    dataset=item.dataset,
                    run_id=run_id,
                    file_name=item.source_label,
                    options=opts,
                )
                merged_warnings = list(item.warnings)
                for finding in part10.findings:
                    if finding.severity in (ComplianceStatus.WARN, ComplianceStatus.FAIL):
                        if finding.detail not in merged_warnings and finding.code != "MISSING_PART10_PREAMBLE":
                            merged_warnings.append(finding.detail)
                staged.append(
                    (
                        item.resource_id,
                        part10,
                        iod_rows,
                        elem_rows,
                        frame_rows,
                        tuple(merged_warnings),
                    )
                )
            except DictionaryServiceError:
                raise
            except Exception as exc:  # pragma: no cover - per-item fault isolation
                logger.warning(
                    "dicom_analysis_item_failed",
                    run_id=run_id,
                    resource_id=item.resource_id,
                    error_type=type(exc).__name__,
                )
                storage_manager.update_analysis(
                    item.resource_id,
                    status=ResourceAnalysisStatus.FAILED,
                    message=f"Compliance analysis failed ({type(exc).__name__}).",
                )

        # Apply series-level boundary air-slice aggregation across all frames in this run
        flat_frames: list[FrameAssessment] = []
        slices: list[tuple[int, int]] = []
        for _, _, _, _, frame_rows, _ in staged:
            start = len(flat_frames)
            flat_frames.extend(frame_rows)
            slices.append((start, len(flat_frames)))

        aggregated_frames = self._series_aggregator.aggregate(flat_frames) if flat_frames else ()
        release_ds = self._settings.RELEASE_DATASET_AFTER_ANALYSIS

        for idx, (resource_id, part10, iod_rows, elem_rows, _, merged_warnings) in enumerate(staged):
            start, end = slices[idx]
            item_frames = aggregated_frames[start:end]
            csv_streams = self._report_writer.render_csv_streams(
                run_id=run_id,
                iod_assessments=iod_rows,
                element_assessments=elem_rows,
                frame_assessments=item_frames,
                redact_phi=opts.redact_phi,
            )
            iod_fails = sum(1 for r in iod_rows if r.compliance_status == ComplianceStatus.FAIL)
            elem_fails = sum(1 for r in elem_rows if r.compliance_status == ComplianceStatus.FAIL)
            elem_warns = sum(1 for r in elem_rows if r.compliance_status == ComplianceStatus.WARN)
            pixel_summary = self._pixel_gate.summarize(item_frames)

            msg = (
                f"Validation completed (Part-10={'PASS' if part10.valid else 'WARN/FAIL'}, "
                f"IOD fails={iod_fails}, Element fails={elem_fails}, Element warns={elem_warns}, "
                f"Frames={pixel_summary.total_evaluated} [GOOD={pixel_summary.good_count}, "
                f"SUSPECT={pixel_summary.suspect_count}, BAD={pixel_summary.bad_count}])."
            )
            storage_manager.update_analysis(
                resource_id,
                status=ResourceAnalysisStatus.COMPLETED,
                message=msg,
                warnings=merged_warnings,
                csv_streams=csv_streams,
                release_dataset=release_ds,
            )

        response = storage_manager.build_run_response(run_id)
        if response is None:  # pragma: no cover - defensive guard
            raise ReportNotFoundError(f"Validation run '{run_id}' expired during analysis.")
        return response

    def _evaluate_stages_2_to_4(
        self,
        *,
        dataset: Dataset,
        run_id: str,
        file_name: str,
        options: ValidationOptions,
    ) -> tuple[
        tuple[IodAssessment, ...],
        tuple[ElementAssessment, ...],
        tuple[DiagnosticNotice, ...],
        tuple[FrameAssessment, ...],
    ]:
        ciod, iod_rows = self._iod_service.validate(dataset, run_id=run_id, file_name=file_name)
        elem_rows, elem_notices = self._element_service.validate_with_notices(
            dataset,
            run_id=run_id,
            ciod=ciod,
            redact_phi=options.redact_phi,
            patient_name_policy=options.patient_name_policy,
        )
        frame_rows = (
            self._pixel_decoder.decode_and_evaluate(dataset, self._pixel_gate) if options.evaluate_pixels else ()
        )
        return iod_rows, elem_rows, elem_notices, frame_rows

    @staticmethod
    def _discover_paths(sources: Path | Sequence[Path], *, recursive: bool) -> tuple[Path, ...]:
        if isinstance(sources, Path):
            if sources.is_file():
                return (sources,)
            if sources.is_dir():
                pattern = "**/*" if recursive else "*"
                files = sorted(
                    p
                    for p in sources.glob(pattern)
                    if p.is_file() and not any(part.startswith(".") for part in p.relative_to(sources).parts)
                )
                return tuple(files)
            return ()
        return tuple(p for p in sources if p.is_file())
