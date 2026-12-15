"""Immutable domain DTOs for Stage 4 pixel decoding and ImageQualityGate assessments."""

from enum import StrEnum

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator


class GateStatus(StrEnum):
    """Frame-level deterministic quality gate classification."""

    GOOD = "GOOD"
    SUSPECT = "SUSPECT"
    BAD = "BAD"


class DecodeStatus(StrEnum):
    """Pixel stream decoding outcome."""

    OK = "OK"
    ERROR = "ERROR"


class DefectCode(StrEnum):
    """Deterministic frame and decoding defect taxonomy."""

    DECODE_FAILURE = "DECODE_FAILURE"
    DIMENSION_MISMATCH = "DIMENSION_MISMATCH"
    ALL_BLACK = "ALL_BLACK"
    ALL_WHITE = "ALL_WHITE"
    UNIFORM_GRAY = "UNIFORM_GRAY"
    WHITE_NOISE = "WHITE_NOISE"
    HORIZONTAL_SYNC_ERROR = "HORIZONTAL_SYNC_ERROR"
    PLANAR_CONFIG_MISMATCH = "PLANAR_CONFIG_MISMATCH"
    RGB_DECODED_AS_YBR = "RGB_DECODED_AS_YBR"
    YBR_RAW_AS_RGB = "YBR_RAW_AS_RGB"
    RGB_BGR_SWAP_SUSPECT = "RGB_BGR_SWAP_SUSPECT"
    BOUNDARY_AIR_SLICE = "BOUNDARY_AIR_SLICE"


class FrameMetrics(BaseModel):
    """Quantitative signal-processing metrics computed by ImageQualityGate."""

    model_config = ConfigDict(frozen=True)

    lag1_corr: float | None = None
    msb_entropy: float | None = None
    shift_ratio: float | None = None
    row_shift_px: int | None = None
    rg_corr: float | None = None
    period3_spike: float | None = None
    neon_green_frac: float | None = None
    teal_bg_frac: float | None = None
    blue_to_red_ratio: float | None = None


class FrameInput(BaseModel):
    """Immutable frame input carrying a read-only NumPy pixel buffer."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    image_id: str
    series_uid: str = ""
    modality: str = "OT"
    transfer_syntax_uid: str = ""
    frame_index: int = Field(default=0, ge=0)
    instance_number: int | None = None
    rows: int = Field(default=0, ge=0)
    columns: int = Field(default=0, ge=0)
    samples_per_pixel: int = Field(default=1, ge=1)
    bits_allocated: int = Field(default=16, ge=1)
    bits_stored: int | None = None
    photometric_interpretation: str = "MONOCHROME2"
    pixels: np.ndarray = Field(exclude=True)

    @field_validator("pixels")
    @classmethod
    def _enforce_readonly_pixels(cls, value: np.ndarray) -> np.ndarray:
        """Mark the pixel array read-only to enforce cross-thread immutability without copying."""
        if not isinstance(value, np.ndarray):
            raise TypeError("FrameInput.pixels must be a numpy.ndarray.")
        if value.flags.writeable:
            value.setflags(write=False)
        return value


class FrameAssessment(BaseModel):
    """Deterministic pixel/frame quality evaluation output."""

    model_config = ConfigDict(frozen=True)

    instance_uid: str
    series_uid: str = ""
    modality: str = "OT"
    transfer_syntax_uid: str = ""
    frame_index: int = Field(default=0, ge=0)
    instance_number: int | None = None
    rows: int = Field(default=0, ge=0)
    columns: int = Field(default=0, ge=0)
    samples_per_pixel: int = Field(default=1, ge=1)
    bits_allocated: int = Field(default=16, ge=1)
    bits_stored: int | None = None
    photometric_interpretation: str = "MONOCHROME2"
    decode_status: DecodeStatus = DecodeStatus.OK
    gate_status: GateStatus = GateStatus.GOOD
    series_context_note: str | None = None
    defect_codes: tuple[DefectCode, ...] = ()
    metrics: FrameMetrics = Field(default_factory=FrameMetrics)
    remediation_hint: str | None = None


class DefectCount(BaseModel):
    """Aggregate count for a single DefectCode."""

    model_config = ConfigDict(frozen=True)

    defect_code: DefectCode
    count: int = Field(ge=0)


class QualityGateSummary(BaseModel):
    """Aggregated ImageQualityGate summary across one file or batch series."""

    model_config = ConfigDict(frozen=True)

    total_evaluated: int = Field(default=0, ge=0)
    good_count: int = Field(default=0, ge=0)
    suspect_count: int = Field(default=0, ge=0)
    bad_count: int = Field(default=0, ge=0)
    defect_breakdown: tuple[DefectCount, ...] = ()
    flagged_images: tuple[FrameAssessment, ...] = ()
