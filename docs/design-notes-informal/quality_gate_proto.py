from collections import Counter
from enum import Enum

import numpy as np
from pydantic import BaseModel, Field


class GateStatus(str, Enum):
    GOOD = "GOOD"
    SUSPECT = "SUSPECT"  # Needs VLM or human review (e.g., possible RGB/BGR swap)
    BAD = "BAD"  # Definite corruption / failed acquisition


class DefectCode(str, Enum):
    ALL_BLACK = "ALL_BLACK"
    ALL_WHITE = "ALL_WHITE"
    UNIFORM_GRAY = "UNIFORM_GRAY"
    WHITE_NOISE = "WHITE_NOISE"
    HORIZONTAL_SYNC_ERROR = "HORIZONTAL_SYNC_ERROR"
    RGB_DECODED_AS_YBR = "RGB_DECODED_AS_YBR"
    YBR_RAW_AS_RGB = "YBR_RAW_AS_RGB"
    PLANAR_CONFIG_MISMATCH = "PLANAR_CONFIG_MISMATCH"
    RGB_BGR_SWAP_SUSPECT = "RGB_BGR_SWAP_SUSPECT"


class FrameInput(BaseModel):
    image_id: str
    series_uid: str = ""
    modality: str = "OT"
    photometric: str = "MONOCHROME2"
    bits_stored: int | None = None
    pixels: np.ndarray = Field(exclude=True)

    model_config = {"arbitrary_types_allowed": True}


class FrameAssessment(BaseModel):
    image_id: str
    series_uid: str
    status: GateStatus
    defects: list[DefectCode] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    remediation_hint: str | None = None


class QualityGateSummary(BaseModel):
    total_evaluated: int
    good_count: int
    suspect_count: int
    bad_count: int
    defect_breakdown: dict[str, int]
    good_images: list[FrameAssessment]
    flagged_images: list[FrameAssessment]  # Contains both SUSPECT and BAD


class ImageQualityGate:
    def __init__(
        self,
        uniform_thresh: float = 0.995,
        shift_ratio_thresh: float = 1.35,
        noise_corr_thresh: float = 0.15,
    ):
        self.uniform_thresh = uniform_thresh
        self.shift_ratio_thresh = shift_ratio_thresh
        self.noise_corr_thresh = noise_corr_thresh

    def _resolve_rails(self, frame: np.ndarray, bits_stored: int | None) -> tuple[float, float]:
        if np.issubdtype(frame.dtype, np.signedinteger):
            eff_bits = bits_stored or (frame.dtype.itemsize * 8)
            if frame.min() >= 0:
                return 0.0, float((1 << (eff_bits - 1)) - 1)
            return float(-(1 << (eff_bits - 1))), float((1 << (eff_bits - 1)) - 1)
        if bits_stored is not None:
            return 0.0, float((1 << bits_stored) - 1)
        if frame.dtype == np.uint8:
            return 0.0, 255.0
        return 0.0, (4095.0 if frame.max() <= 4095 else 65535.0)

    def _inspect_color_defects(
        self, rgb: np.ndarray, modality: str
    ) -> tuple[list[DefectCode], dict[str, float], list[str]]:
        defects: list[DefectCode] = []
        hints: list[str] = []
        arr = rgb.astype(np.float32)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

        # 1. PlanarConfiguration mismatch (interleaved vs planar splits R/G/B into separate image bands)
        r_flat, g_flat = r.ravel(), g.ravel()
        if r_flat.std() > 1.0 and g_flat.std() > 1.0:
            rg_corr = float(np.corrcoef(r_flat, g_flat)[0, 1])
        else:
            rg_corr = 1.0

        # Check period-3 horizontal energy (signature of RGBRGB read as planar RRR...GGG...BBB...)
        row_fft = np.abs(np.fft.rfft(r - r.mean(axis=1, keepdims=True), axis=1)).mean(axis=0)
        w = r.shape[1]
        period3_bin = w // 3
        period3_spike = float(row_fft[period3_bin] / (np.median(row_fft[1:]) + 1e-6)) if period3_bin > 2 else 0.0

        if rg_corr < 0.25 or period3_spike > 8.0:
            defects.append(DefectCode.PLANAR_CONFIG_MISMATCH)
            hints.append("Flip PlanarConfiguration between 0 (interleaved) and 1 (planar).")

        # 2. RGB decoded a second time as YBR -> dark pixels shift to neon green (0, ~135, 0)
        dark_rb_mask = (r < 30) & (b < 30)
        neon_green_frac = float(np.mean(dark_rb_mask & (g > 95) & (g < 175)))
        if neon_green_frac > 0.15:
            defects.append(DefectCode.RGB_DECODED_AS_YBR)
            hints.append("Buffer is already RGB; skip YBR-to-RGB conversion or set PhotometricInterpretation=RGB.")

        # 3. Raw YBR bytes rendered directly as RGB -> black background sits at teal (0, 128, 128)
        teal_bg_frac = float(np.mean((r < 30) & (np.abs(g - 128) < 16) & (np.abs(b - 128) < 16)))
        if teal_bg_frac > 0.15:
            defects.append(DefectCode.YBR_RAW_AS_RGB)
            hints.append("Apply BT.601 YBR_FULL-to-RGB color conversion.")

        # 4. RGB <-> BGR channel swap check on saturated foreground pixels
        max_c = np.maximum(np.maximum(r, g), b)
        min_c = np.minimum(np.minimum(r, g), b)
        chroma_mask = (max_c > 35) & ((max_c - min_c) > 20)
        blue_to_red_ratio = 1.0
        if np.sum(chroma_mask) > 100 and not defects:
            mean_r = float(r[chroma_mask].mean()) + 1e-6
            mean_b = float(b[chroma_mask].mean())
            blue_to_red_ratio = mean_b / mean_r
            if modality.upper() in {"ES", "XC", "VL", "GM", "SM"} and blue_to_red_ratio > 1.30:
                defects.append(DefectCode.RGB_BGR_SWAP_SUSPECT)
                hints.append("Verify Red/Blue channel order (possible BGR buffer).")

        metrics = {
            "rg_corr": round(rg_corr, 4),
            "period3_spike": round(period3_spike, 2),
            "neon_green_frac": round(neon_green_frac, 4),
            "teal_bg_frac": round(teal_bg_frac, 4),
            "blue_to_red_ratio": round(blue_to_red_ratio, 3),
        }
        return defects, metrics, hints

    def evaluate_frame(self, item: FrameInput) -> FrameAssessment:
        pixels = item.pixels
        is_color = pixels.ndim == 3 and pixels.shape[2] == 3
        luma = pixels.mean(axis=2) if is_color else pixels

        defects: list[DefectCode] = []
        hints: list[str] = []
        metrics: dict[str, float] = {}

        # A. All-Black / All-White / Flat-Field Check
        low_rail, high_rail = self._resolve_rails(pixels, item.bits_stored)
        tol = max(1.0, 0.01 * (high_rail - low_rail))
        low_frac = float(np.mean(luma <= low_rail + tol))
        high_frac = float(np.mean(luma >= high_rail - tol))

        inverted = item.photometric.strip().upper() == "MONOCHROME1"
        black_frac = high_frac if inverted else low_frac
        white_frac = low_frac if inverted else high_frac

        if black_frac >= self.uniform_thresh:
            defects.append(DefectCode.ALL_BLACK)
            hints.append("Verify detector exposure or window/level bounds.")
        elif white_frac >= self.uniform_thresh:
            defects.append(DefectCode.ALL_WHITE)
            hints.append("Check for detector saturation or 0xFF buffer fill.")
        else:
            p1, p99 = np.percentile(luma, [1, 99])
            if (p99 - p1) <= tol:
                defects.append(DefectCode.UNIFORM_GRAY)
                hints.append("Frame has near-zero dynamic range.")

        # B. Structural Checks (White Noise & Horizontal Sync Stride Error)
        if not defects:
            arr = luma.astype(np.float32)
            h, w = arr.shape
            dx = arr[:, :-1] - arr[:, :-1].mean()
            dx_next = arr[:, 1:] - arr[:, 1:].mean()
            denom = float(np.linalg.norm(dx) * np.linalg.norm(dx_next)) + 1e-6
            lag1_corr = float(np.sum(dx * dx_next) / denom)
            metrics["lag1_corr"] = round(lag1_corr, 4)

            if not is_color and pixels.dtype in (np.uint16, np.int16):
                msb = (pixels.view(np.uint16) >> 8).astype(np.uint8)
            else:
                msb = np.clip(luma, 0, 255).astype(np.uint8)
            counts = np.bincount(msb.ravel(), minlength=256)
            probs = counts[counts > 0] / msb.size
            msb_entropy = float(-np.sum(probs * np.log2(probs)))
            metrics["msb_entropy"] = round(msb_entropy, 3)

            if lag1_corr < self.noise_corr_thresh and msb_entropy > 7.2:
                defects.append(DefectCode.WHITE_NOISE)
                hints.append("Compressed bitstream or wrong endianness decoded as raw pixels.")
            else:
                row_std = arr.std(axis=1)
                active = (row_std[:-1] > 1e-3) & (row_std[1:] > 1e-3)
                if np.sum(active) >= 8:
                    rows_norm = (arr - arr.mean(axis=1, keepdims=True)) / (row_std[:, None] + 1e-6)
                    f_rows = np.fft.rfft(rows_norm, axis=1)
                    cross = f_rows[:-1][active] * np.conj(f_rows[1:][active])
                    mean_corr = np.abs(np.fft.irfft(cross, n=w, axis=1)).mean(axis=0)
                    zero_val = float(mean_corr[0]) + 1e-6
                    search = mean_corr.copy()
                    search[[0, 1, w - 1]] = 0.0
                    peak_idx = int(np.argmax(search))
                    shift_ratio = float(search[peak_idx] / zero_val)
                    peak_lag = peak_idx if peak_idx <= w // 2 else peak_idx - w
                    metrics["shift_ratio"] = round(shift_ratio, 3)
                    metrics["row_shift_px"] = float(peak_lag)

                    if shift_ratio > self.shift_ratio_thresh and abs(peak_lag) >= 2:
                        defects.append(DefectCode.HORIZONTAL_SYNC_ERROR)
                        hints.append(f"Re-slice buffer with stride adjusted by {-peak_lag} px/row.")

        # C. Color Channel Checks (3-Channel Frames Only)
        if is_color and DefectCode.ALL_BLACK not in defects and DefectCode.ALL_WHITE not in defects:
            c_defects, c_metrics, c_hints = self._inspect_color_defects(pixels, item.modality)
            defects.extend(c_defects)
            metrics.update(c_metrics)
            hints.extend(c_hints)

        # Determine Final Gate Status
        if not defects:
            status = GateStatus.GOOD
        elif defects == [DefectCode.RGB_BGR_SWAP_SUSPECT]:
            status = GateStatus.SUSPECT
        else:
            status = GateStatus.BAD

        return FrameAssessment(
            image_id=item.image_id,
            series_uid=item.series_uid,
            status=status,
            defects=defects,
            metrics=metrics,
            remediation_hint=" ".join(hints) if hints else None,
        )

    def evaluate_batch(self, frames: list[FrameInput]) -> QualityGateSummary:
        results = [self.evaluate_frame(f) for f in frames]
        good = [r for r in results if r.status == GateStatus.GOOD]
        flagged = [r for r in results if r.status != GateStatus.GOOD]
        defect_counts = Counter(d.value for r in flagged for d in r.defects)

        return QualityGateSummary(
            total_evaluated=len(results),
            good_count=len(good),
            suspect_count=sum(1 for r in flagged if r.status == GateStatus.SUSPECT),
            bad_count=sum(1 for r in flagged if r.status == GateStatus.BAD),
            defect_breakdown=dict(defect_counts),
            good_images=good,
            flagged_images=flagged,
        )
