"""Stage 4: Pixel decoding, vectorized ImageQualityGate, and series boundary aggregation services."""

from collections.abc import Iterator, Sequence

from pydicom.dataset import Dataset

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.pixel import FrameAssessment, FrameInput, QualityGateSummary

logger = get_logger(__name__)


class PixelDecoderService:
    """Decodes uncompressed and encapsulated DICOM pixel buffers frame-by-frame (REQ-FUN-008, REQ-PERF-003)."""

    def iter_frames(self, dataset: Dataset) -> Iterator[FrameInput]:
        """Yield read-only FrameInput objects one frame at a time to bound peak memory usage."""
        raise NotImplementedError("PixelDecoderService.iter_frames is not yet implemented.")


class ImageQualityGateService:
    """Deterministic sub-millisecond NumPy pixel/frame integrity gate (REQ-FUN-009, REQ-FUN-010, REQ-PERF-001)."""

    def __init__(
        self,
        *,
        uniform_thresh: float = 0.995,
        shift_ratio_thresh: float = 1.35,
        noise_corr_thresh: float = 0.15,
    ) -> None:
        self.uniform_thresh = uniform_thresh
        self.shift_ratio_thresh = shift_ratio_thresh
        self.noise_corr_thresh = noise_corr_thresh

    def evaluate_frame(self, item: FrameInput) -> FrameAssessment:
        """Evaluate a single decoded 2D frame and classify it as GOOD, SUSPECT, or BAD."""
        raise NotImplementedError("ImageQualityGateService.evaluate_frame is not yet implemented.")

    def summarize(self, assessments: Sequence[FrameAssessment]) -> QualityGateSummary:
        """Aggregate per-frame assessments into a QualityGateSummary."""
        raise NotImplementedError("ImageQualityGateService.summarize is not yet implemented.")


class SeriesBoundaryAggregatorService:
    """Evaluates multi-slice series context to annotate benign CT/MR/PT boundary air slices (REQ-FUN-011)."""

    def aggregate(self, assessments: Sequence[FrameAssessment]) -> tuple[FrameAssessment, ...]:
        """Apply series-level ordering and boundary air-slice rules across frame assessments."""
        raise NotImplementedError("SeriesBoundaryAggregatorService.aggregate is not yet implemented.")
