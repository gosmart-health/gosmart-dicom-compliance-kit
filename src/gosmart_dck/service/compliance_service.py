"""Primary 4-stage pipeline orchestrator and GoSmart Graphite in-process Python SDK (REQ-INT-001)."""

from collections.abc import Sequence
from pathlib import Path

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.validation import (
    BatchValidationResult,
    FileValidationResult,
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

logger = get_logger(__name__)


class ComplianceValidator:
    """In-process Python SDK and 4-stage compliance orchestrator for single files and batches."""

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
        self._element_service = element_service or ElementValidatorService(dictionary_client=self._dictionary_client)
        self._pixel_decoder = pixel_decoder or PixelDecoderService()
        self._pixel_gate = pixel_gate or ImageQualityGateService()
        self._series_aggregator = series_aggregator or SeriesBoundaryAggregatorService()
        self._report_writer = report_writer or CsvReportWriterService(settings=self._settings)

    def validate_file(
        self,
        source: DicomSource,
        options: ValidationOptions | None = None,
    ) -> FileValidationResult:
        """Execute Stages 1-4 synchronously for a single DICOM Path, bytes payload, or binary stream."""
        raise NotImplementedError("ComplianceValidator.validate_file is not yet implemented.")

    def validate_batch(
        self,
        sources: Path | Sequence[Path],
        options: ValidationOptions | None = None,
    ) -> BatchValidationResult:
        """Execute Stages 1-4 across a local directory or explicit sequence of DICOM files."""
        raise NotImplementedError("ComplianceValidator.validate_batch is not yet implemented.")
