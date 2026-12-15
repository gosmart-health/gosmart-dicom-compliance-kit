"""Stage 4: Pixel decoding, vectorized ImageQualityGate, and series boundary aggregation services."""

from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from typing import Final

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.pixels import decoders as pixel_decoders
from pydicom.pixels import iter_pixels
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.pixel import (
    DecodeStatus,
    DefectCode,
    DefectCount,
    FrameAssessment,
    FrameInput,
    FrameMetrics,
    GateStatus,
    QualityGateSummary,
)

logger = get_logger(__name__)

_PIXEL_DATA_TAGS: Final[tuple[int, ...]] = (0x7FE00010, 0x7FE00008, 0x7FE00009)
_UNCOMPRESSED_SYNTAXES: Final[frozenset[str]] = frozenset(
    {
        str(ImplicitVRLittleEndian),
        str(ExplicitVRLittleEndian),
        str(ExplicitVRBigEndian),
        "1.2.840.10008.1.2.1.99",  # Deflated Explicit VR Little Endian
    }
)
_VISIBLE_LIGHT_MODALITIES: Final[frozenset[str]] = frozenset({"ES", "XC", "VL", "GM", "SM"})
_VOLUMETRIC_MODALITIES: Final[frozenset[str]] = frozenset({"CT", "MR", "PT"})


def _safe_int(value: object, default: int | None = None) -> int | None:
    if value is None:
        return default
    try:
        return int(str(value).strip())
    except TypeError, ValueError:
        return default


def _infer_transfer_syntax(dataset: Dataset) -> str:
    """Resolve declared TransferSyntaxUID or infer uncompressed TransferSyntaxUID for headerless datasets."""
    file_meta = getattr(dataset, "file_meta", None)
    raw_ts = str(getattr(file_meta, "TransferSyntaxUID", "") or "").strip() if file_meta is not None else ""
    if raw_ts:
        return raw_ts

    orig_enc = getattr(dataset, "original_encoding", None)
    if isinstance(orig_enc, tuple) and len(orig_enc) == 2:
        is_implicit_vr, is_little_endian = bool(orig_enc[0]), bool(orig_enc[1])
        if is_implicit_vr:
            return str(ImplicitVRLittleEndian)
        return str(ExplicitVRLittleEndian if is_little_endian else ExplicitVRBigEndian)
    return str(ExplicitVRLittleEndian)


class PixelDecoderService:
    """Decodes uncompressed and encapsulated DICOM pixel buffers frame-by-frame (REQ-FUN-008, REQ-PERF-003)."""

    @staticmethod
    def has_pixel_data(dataset: Dataset) -> bool:
        """Return True if dataset contains PixelData, FloatPixelData, or DoubleFloatPixelData."""
        return any(tag in dataset and not dataset[tag].is_empty for tag in _PIXEL_DATA_TAGS)

    @staticmethod
    def available_transfer_syntaxes() -> frozenset[str]:
        """Return the set of DICOM Transfer Syntax UIDs backed by active pydicom pixel decoders."""
        available: set[str] = set()
        for name in dir(pixel_decoders):
            if not name.endswith("Decoder"):
                continue
            decoder = getattr(pixel_decoders, name, None)
            if decoder is not None and getattr(decoder, "is_available", False):
                uid = getattr(decoder, "UID", None)
                if uid:
                    available.add(str(uid))
        return frozenset(available)

    def iter_frames(self, dataset: Dataset) -> Iterator[FrameInput]:
        """Yield read-only FrameInput objects one frame at a time to bound peak memory usage."""
        if not self.has_pixel_data(dataset):
            return

        meta = self._extract_pixel_metadata(dataset)
        inferred_ts = meta["transfer_syntax_uid"]

        # Temporarily populate missing TransferSyntaxUID on headerless datasets so pydicom can decode raw pixels
        if not hasattr(dataset, "file_meta") or dataset.file_meta is None:
            dataset.file_meta = FileMetaDataset()
        had_ts = "TransferSyntaxUID" in dataset.file_meta
        if not had_ts and inferred_ts:
            dataset.file_meta.TransferSyntaxUID = inferred_ts  # type: ignore[assignment]

        try:
            for frame_idx, raw_frame in enumerate(iter_pixels(dataset)):
                frame_arr = np.asarray(raw_frame)
                if (
                    frame_arr.ndim == 3
                    and meta["samples_per_pixel"] == 3
                    and frame_arr.shape[0] == 3
                    and frame_arr.shape[-1] != 3
                ):
                    frame_arr = np.moveaxis(frame_arr, 0, -1)
                elif frame_arr.ndim < 2:
                    frame_arr = np.atleast_2d(frame_arr)

                if frame_arr.flags.writeable:
                    frame_arr.setflags(write=False)

                yield FrameInput(
                    image_id=meta["instance_uid"],
                    series_uid=meta["series_uid"],
                    modality=meta["modality"],
                    transfer_syntax_uid=meta["declared_ts"] or inferred_ts,
                    frame_index=frame_idx,
                    instance_number=meta["instance_number"],
                    rows=int(frame_arr.shape[0]) if frame_arr.ndim >= 2 else meta["rows"],
                    columns=int(frame_arr.shape[1]) if frame_arr.ndim >= 2 else meta["columns"],
                    samples_per_pixel=meta["samples_per_pixel"],
                    bits_allocated=meta["bits_allocated"],
                    bits_stored=meta["bits_stored"],
                    photometric_interpretation=meta["photometric"],
                    pixels=frame_arr,
                )
        finally:
            if not had_ts and "TransferSyntaxUID" in dataset.file_meta:
                del dataset.file_meta["TransferSyntaxUID"]

    def decode_and_evaluate(
        self,
        dataset: Dataset,
        gate: "ImageQualityGateService",
    ) -> tuple[FrameAssessment, ...]:
        """Fault-contained decode + frame evaluation capturing DECODE_FAILURE and DIMENSION_MISMATCH."""
        if not self.has_pixel_data(dataset):
            return ()

        meta = self._extract_pixel_metadata(dataset)
        stride_hint = self._check_uncompressed_buffer_length(dataset, meta)

        assessments: list[FrameAssessment] = []
        try:
            for frame_input in self.iter_frames(dataset):
                geom_mismatch = self._check_frame_geometry(frame_input, meta)
                evaluated = gate.evaluate_frame(frame_input)
                if geom_mismatch or stride_hint:
                    merged_defects = list(evaluated.defect_codes)
                    if DefectCode.DIMENSION_MISMATCH not in merged_defects:
                        merged_defects.insert(0, DefectCode.DIMENSION_MISMATCH)
                    hints = [h for h in (geom_mismatch, stride_hint, evaluated.remediation_hint) if h]
                    evaluated = evaluated.model_copy(
                        update={
                            "gate_status": GateStatus.BAD,
                            "defect_codes": tuple(merged_defects),
                            "remediation_hint": " ".join(hints) if hints else None,
                        }
                    )
                assessments.append(evaluated)
        except Exception as exc:
            hint_parts = [f"Pixel bitstream decode failed ({type(exc).__name__}): {str(exc).splitlines()[0][:180]}"]
            if stride_hint:
                hint_parts.append(stride_hint)
            defects = [DefectCode.DECODE_FAILURE]
            if stride_hint:
                defects.append(DefectCode.DIMENSION_MISMATCH)
            assessments.append(
                FrameAssessment(
                    instance_uid=meta["instance_uid"],
                    series_uid=meta["series_uid"],
                    modality=meta["modality"],
                    transfer_syntax_uid=meta["declared_ts"] or meta["transfer_syntax_uid"],
                    frame_index=0,
                    instance_number=meta["instance_number"],
                    rows=meta["rows"],
                    columns=meta["columns"],
                    samples_per_pixel=max(meta["samples_per_pixel"], 1),
                    bits_allocated=max(meta["bits_allocated"], 1),
                    bits_stored=meta["bits_stored"],
                    photometric_interpretation=meta["photometric"],
                    decode_status=DecodeStatus.ERROR,
                    gate_status=GateStatus.BAD,
                    defect_codes=tuple(defects),
                    remediation_hint=" ".join(hint_parts),
                )
            )
        return tuple(assessments)

    @staticmethod
    def _extract_pixel_metadata(dataset: Dataset) -> dict[str, any]:  # type: ignore[valid-type]
        file_meta = getattr(dataset, "file_meta", None)
        declared_ts = str(getattr(file_meta, "TransferSyntaxUID", "") or "").strip() if file_meta is not None else ""
        return {
            "instance_uid": str(getattr(dataset, "SOPInstanceUID", "") or "").strip() or "unknown",
            "series_uid": str(getattr(dataset, "SeriesInstanceUID", "") or "").strip(),
            "modality": str(getattr(dataset, "Modality", "") or "OT").strip() or "OT",
            "declared_ts": declared_ts,
            "transfer_syntax_uid": declared_ts or _infer_transfer_syntax(dataset),
            "instance_number": _safe_int(getattr(dataset, "InstanceNumber", None)),
            "rows": _safe_int(getattr(dataset, "Rows", None), 0) or 0,
            "columns": _safe_int(getattr(dataset, "Columns", None), 0) or 0,
            "num_frames": max(_safe_int(getattr(dataset, "NumberOfFrames", None), 1) or 1, 1),
            "samples_per_pixel": max(_safe_int(getattr(dataset, "SamplesPerPixel", None), 1) or 1, 1),
            "bits_allocated": max(_safe_int(getattr(dataset, "BitsAllocated", None), 16) or 16, 1),
            "bits_stored": _safe_int(getattr(dataset, "BitsStored", None)),
            "photometric": str(getattr(dataset, "PhotometricInterpretation", "") or "MONOCHROME2").strip()
            or "MONOCHROME2",
        }

    @staticmethod
    def _check_uncompressed_buffer_length(dataset: Dataset, meta: dict[str, object]) -> str | None:
        ts = str(meta["transfer_syntax_uid"])
        if ts not in _UNCOMPRESSED_SYNTAXES or 0x7FE00010 not in dataset:
            return None
        raw = dataset[0x7FE00010].value
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            return None
        rows = int(meta["rows"])  # type: ignore[arg-type]
        cols = int(meta["columns"])  # type: ignore[arg-type]
        spp = int(meta["samples_per_pixel"])  # type: ignore[arg-type]
        bits = int(meta["bits_allocated"])  # type: ignore[arg-type]
        frames = int(meta["num_frames"])  # type: ignore[arg-type]
        if rows <= 0 or cols <= 0:
            return None

        total_bits = rows * cols * spp * bits * frames
        expected_bytes = (total_bits + 7) // 8
        padded_expected = expected_bytes + (expected_bytes % 2)
        actual_bytes = len(raw)
        if actual_bytes in (expected_bytes, padded_expected):
            return None

        bytes_per_sample = max(bits // 8, 1) * spp
        for align in (4, 8, 16):
            padded_row_bytes = ((cols * bytes_per_sample + align - 1) // align) * align
            candidate = padded_row_bytes * rows * frames
            if actual_bytes in (candidate, candidate + (candidate % 2)):
                return (
                    f"Uncompressed PixelData length ({actual_bytes} B) matches {align}-byte row-stride padding "
                    f"rather than declared {expected_bytes} B."
                )
        return f"Uncompressed PixelData byte length ({actual_bytes} B) disagrees with expected {expected_bytes} B."

    @staticmethod
    def _check_frame_geometry(frame: FrameInput, meta: dict[str, object]) -> str | None:
        exp_rows = int(meta["rows"])  # type: ignore[arg-type]
        exp_cols = int(meta["columns"])  # type: ignore[arg-type]
        exp_spp = int(meta["samples_per_pixel"])  # type: ignore[arg-type]
        actual_shape = frame.pixels.shape

        if exp_rows > 0 and actual_shape[0] != exp_rows:
            return f"Decoded frame height ({actual_shape[0]}) mismatches Rows ({exp_rows})."
        if exp_cols > 0 and len(actual_shape) >= 2 and actual_shape[1] != exp_cols:
            return f"Decoded frame width ({actual_shape[1]}) mismatches Columns ({exp_cols})."
        if exp_spp == 3 and (frame.pixels.ndim != 3 or actual_shape[2] != 3):
            return f"Decoded frame channels ({actual_shape}) mismatch SamplesPerPixel=3."
        return None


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

    def _resolve_rails(self, frame: np.ndarray, bits_stored: int | None) -> tuple[float, float]:
        if np.issubdtype(frame.dtype, np.signedinteger):
            eff_bits = bits_stored or (frame.dtype.itemsize * 8)
            if int(frame.min()) >= 0:
                return 0.0, float((1 << max(eff_bits - 1, 1)) - 1)
            return float(-(1 << max(eff_bits - 1, 1))), float((1 << max(eff_bits - 1, 1)) - 1)
        if bits_stored is not None and bits_stored > 0:
            return 0.0, float((1 << bits_stored) - 1)
        if frame.dtype == np.uint8:
            return 0.0, 255.0
        max_val = float(frame.max()) if frame.size > 0 else 65535.0
        return 0.0, (4095.0 if max_val <= 4095.0 else 65535.0)

    def _inspect_color_defects(
        self,
        rgb: np.ndarray,
        modality: str,
    ) -> tuple[list[DefectCode], dict[str, float], list[str]]:
        defects: list[DefectCode] = []
        hints: list[str] = []
        arr = rgb.astype(np.float32)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

        # 1. PlanarConfiguration mismatch
        r_flat, g_flat = r.ravel(), g.ravel()
        if float(r_flat.std()) > 1.0 and float(g_flat.std()) > 1.0:
            corr_val = float(np.corrcoef(r_flat, g_flat)[0, 1])
            rg_corr = 0.0 if np.isnan(corr_val) else corr_val
        else:
            rg_corr = 1.0

        row_fft = np.abs(np.fft.rfft(r - r.mean(axis=1, keepdims=True), axis=1)).mean(axis=0)
        width = r.shape[1]
        period3_bin = width // 3
        period3_spike = (
            float(row_fft[period3_bin] / (float(np.median(row_fft[1:])) + 1e-6))
            if period3_bin > 2 and row_fft.size > period3_bin
            else 0.0
        )

        if rg_corr < 0.25 or period3_spike > 8.0:
            defects.append(DefectCode.PLANAR_CONFIG_MISMATCH)
            hints.append("Flip PlanarConfiguration between 0 (interleaved) and 1 (planar).")

        # 2. RGB decoded a second time as YBR -> dark pixels shift to neon green
        dark_rb_mask = (r < 30.0) & (b < 30.0)
        neon_green_frac = float(np.mean(dark_rb_mask & (g > 95.0) & (g < 175.0)))
        if neon_green_frac > 0.15:
            defects.append(DefectCode.RGB_DECODED_AS_YBR)
            hints.append("Buffer is already RGB; skip YBR-to-RGB conversion or set PhotometricInterpretation=RGB.")

        # 3. Raw YBR bytes rendered directly as RGB -> black background sits at teal (0, ~128, ~128)
        teal_bg_frac = float(np.mean((r < 30.0) & (np.abs(g - 128.0) < 16.0) & (np.abs(b - 128.0) < 16.0)))
        if teal_bg_frac > 0.15:
            defects.append(DefectCode.YBR_RAW_AS_RGB)
            hints.append("Apply BT.601 YBR_FULL-to-RGB color conversion.")

        # 4. RGB <-> BGR channel swap check on saturated foreground pixels
        max_c = np.maximum(np.maximum(r, g), b)
        min_c = np.minimum(np.minimum(r, g), b)
        chroma_mask = (max_c > 35.0) & ((max_c - min_c) > 20.0)
        blue_to_red_ratio = 1.0
        if int(np.sum(chroma_mask)) > 100 and not defects:
            mean_r = float(r[chroma_mask].mean()) + 1e-6
            mean_b = float(b[chroma_mask].mean())
            blue_to_red_ratio = mean_b / mean_r
            if modality.strip().upper() in _VISIBLE_LIGHT_MODALITIES and blue_to_red_ratio > 1.30:
                defects.append(DefectCode.RGB_BGR_SWAP_SUSPECT)
                hints.append("Verify Red/Blue channel order (possible BGR buffer).")

        color_metrics = {
            "rg_corr": round(rg_corr, 4),
            "period3_spike": round(period3_spike, 2),
            "neon_green_frac": round(neon_green_frac, 4),
            "teal_bg_frac": round(teal_bg_frac, 4),
            "blue_to_red_ratio": round(blue_to_red_ratio, 3),
        }
        return defects, color_metrics, hints

    def evaluate_frame(self, item: FrameInput) -> FrameAssessment:
        """Evaluate a single decoded 2D frame and classify it as GOOD, SUSPECT, or BAD."""
        pixels = item.pixels
        if pixels.size == 0 or pixels.ndim < 2:
            return FrameAssessment(
                instance_uid=item.image_id,
                series_uid=item.series_uid,
                modality=item.modality,
                transfer_syntax_uid=item.transfer_syntax_uid,
                frame_index=item.frame_index,
                instance_number=item.instance_number,
                rows=item.rows,
                columns=item.columns,
                samples_per_pixel=item.samples_per_pixel,
                bits_allocated=item.bits_allocated,
                bits_stored=item.bits_stored,
                photometric_interpretation=item.photometric_interpretation,
                decode_status=DecodeStatus.ERROR,
                gate_status=GateStatus.BAD,
                defect_codes=(DefectCode.DECODE_FAILURE,),
                remediation_hint="Decoded pixel array is empty or lacks 2D spatial dimensions.",
            )

        is_color = pixels.ndim == 3 and pixels.shape[2] == 3
        luma = pixels.astype(np.float32).mean(axis=2) if is_color else pixels.astype(np.float32)

        defects: list[DefectCode] = []
        hints: list[str] = []
        lag1_corr: float | None = None
        msb_entropy: float | None = None
        shift_ratio: float | None = None
        row_shift_px: int | None = None
        color_metrics: dict[str, float] = {}

        # A. All-Black / All-White / Uniform Flat-Field Check
        low_rail, high_rail = self._resolve_rails(pixels, item.bits_stored)
        tol = max(1.0, 0.01 * (high_rail - low_rail))
        low_frac = float(np.mean(luma <= low_rail + tol))
        high_frac = float(np.mean(luma >= high_rail - tol))

        inverted = item.photometric_interpretation.strip().upper() == "MONOCHROME1"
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
            if float(p99 - p1) <= tol:
                defects.append(DefectCode.UNIFORM_GRAY)
                hints.append("Frame has near-zero dynamic range.")

        # B. Structural Checks (White Noise & Horizontal Sync Stride Error)
        if not defects and luma.shape[0] >= 2 and luma.shape[1] >= 4:
            width = luma.shape[1]
            dx = luma[:, :-1] - float(luma[:, :-1].mean())
            dx_next = luma[:, 1:] - float(luma[:, 1:].mean())
            denom = float(np.linalg.norm(dx) * np.linalg.norm(dx_next)) + 1e-6
            lag1_corr = round(float(np.sum(dx * dx_next) / denom), 4)

            if not is_color and pixels.dtype in (np.uint16, np.int16):
                raw_u16 = pixels.view(np.uint16)
                bs = item.bits_stored
                fits_stored = False
                if bs is not None and 1 <= bs < 16:
                    if np.issubdtype(pixels.dtype, np.signedinteger):
                        half = 1 << (bs - 1)
                        pmin, pmax = int(pixels.min()), int(pixels.max())
                        fits_stored = (pmin >= -half and pmax < half) or (pmin >= 0 and pmax < (1 << bs))
                    else:
                        fits_stored = int(raw_u16.max()) < (1 << bs)
                shift = max(bs - 8, 0) if (fits_stored and bs is not None) else 8
                msb = ((raw_u16 >> shift) & 0xFF).astype(np.uint8)
            else:
                msb = np.clip(luma, 0.0, 255.0).astype(np.uint8)
            counts = np.bincount(msb.ravel(), minlength=256)
            probs = counts[counts > 0] / float(msb.size)
            msb_entropy = round(float(-np.sum(probs * np.log2(probs))), 3)

            if lag1_corr < self.noise_corr_thresh and msb_entropy > 7.2:
                defects.append(DefectCode.WHITE_NOISE)
                hints.append("Compressed bitstream or wrong endianness decoded as raw pixels.")
            elif width >= 8:
                row_std = luma.std(axis=1)
                active = (row_std[:-1] > 1e-3) & (row_std[1:] > 1e-3)
                if int(np.sum(active)) >= 8:
                    rows_norm = (luma - luma.mean(axis=1, keepdims=True)) / (row_std[:, None] + 1e-6)
                    f_rows = np.fft.rfft(rows_norm, axis=1)
                    cross = f_rows[:-1][active] * np.conj(f_rows[1:][active])
                    mean_corr = np.abs(np.fft.irfft(cross, n=width, axis=1)).mean(axis=0)
                    zero_val = float(mean_corr[0]) + 1e-6
                    search = mean_corr.copy()
                    search[[0, 1, width - 1]] = 0.0
                    peak_idx = int(np.argmax(search))
                    shift_ratio = round(float(search[peak_idx] / zero_val), 3)
                    peak_lag = peak_idx if peak_idx <= width // 2 else peak_idx - width
                    row_shift_px = int(peak_lag)

                    if shift_ratio > self.shift_ratio_thresh and abs(peak_lag) >= 2:
                        defects.append(DefectCode.HORIZONTAL_SYNC_ERROR)
                        hints.append(f"Re-slice buffer with stride adjusted by {-peak_lag} px/row.")

        # C. Color Channel Checks (3-Channel Frames Only)
        if is_color and DefectCode.ALL_BLACK not in defects and DefectCode.ALL_WHITE not in defects:
            c_defects, color_metrics, c_hints = self._inspect_color_defects(pixels, item.modality)
            defects.extend(c_defects)
            hints.extend(c_hints)

        if not defects:
            gate_status = GateStatus.GOOD
        elif defects in ([DefectCode.RGB_BGR_SWAP_SUSPECT], [DefectCode.BOUNDARY_AIR_SLICE]):
            gate_status = GateStatus.SUSPECT
        else:
            gate_status = GateStatus.BAD

        metrics = FrameMetrics(
            lag1_corr=lag1_corr,
            msb_entropy=msb_entropy,
            shift_ratio=shift_ratio,
            row_shift_px=row_shift_px,
            rg_corr=color_metrics.get("rg_corr"),
            period3_spike=color_metrics.get("period3_spike"),
            neon_green_frac=color_metrics.get("neon_green_frac"),
            teal_bg_frac=color_metrics.get("teal_bg_frac"),
            blue_to_red_ratio=color_metrics.get("blue_to_red_ratio"),
        )

        return FrameAssessment(
            instance_uid=item.image_id,
            series_uid=item.series_uid,
            modality=item.modality,
            transfer_syntax_uid=item.transfer_syntax_uid,
            frame_index=item.frame_index,
            instance_number=item.instance_number,
            rows=item.rows or int(pixels.shape[0]),
            columns=item.columns or int(pixels.shape[1]),
            samples_per_pixel=item.samples_per_pixel,
            bits_allocated=item.bits_allocated,
            bits_stored=item.bits_stored,
            photometric_interpretation=item.photometric_interpretation,
            decode_status=DecodeStatus.OK,
            gate_status=gate_status,
            defect_codes=tuple(defects),
            metrics=metrics,
            remediation_hint=" ".join(hints) if hints else None,
        )

    def summarize(self, assessments: Sequence[FrameAssessment]) -> QualityGateSummary:
        """Aggregate per-frame assessments into a QualityGateSummary."""
        good_count = sum(1 for item in assessments if item.gate_status == GateStatus.GOOD)
        suspect_count = sum(1 for item in assessments if item.gate_status == GateStatus.SUSPECT)
        bad_count = sum(1 for item in assessments if item.gate_status == GateStatus.BAD)
        flagged = tuple(item for item in assessments if item.gate_status != GateStatus.GOOD)
        counts = Counter(code for item in flagged for code in item.defect_codes)
        breakdown = tuple(
            DefectCount(defect_code=code, count=count)
            for code, count in sorted(counts.items(), key=lambda kv: kv[0].value)
        )
        return QualityGateSummary(
            total_evaluated=len(assessments),
            good_count=good_count,
            suspect_count=suspect_count,
            bad_count=bad_count,
            defect_breakdown=breakdown,
            flagged_images=flagged,
        )


class SeriesBoundaryAggregatorService:
    """Evaluates multi-slice series context to annotate benign CT/MR/PT boundary air slices (REQ-FUN-011)."""

    def aggregate(self, assessments: Sequence[FrameAssessment]) -> tuple[FrameAssessment, ...]:
        """Apply series-level ordering and boundary air-slice rules across frame assessments."""
        if not assessments:
            return ()

        grouped: dict[str, list[tuple[int, FrameAssessment]]] = defaultdict(list)
        for orig_idx, assessment in enumerate(assessments):
            series_key = assessment.series_uid or f"__single__:{assessment.instance_uid}"
            grouped[series_key].append((orig_idx, assessment))

        updated_by_index: dict[int, FrameAssessment] = {}
        for _, entries in grouped.items():
            sorted_entries = sorted(
                entries,
                key=lambda pair: (
                    pair[1].instance_number if pair[1].instance_number is not None else pair[0],
                    pair[1].frame_index,
                    pair[0],
                ),
            )
            frames = [pair[1] for pair in sorted_entries]
            n_frames = len(frames)
            modality = frames[0].modality.strip().upper() if frames else ""

            def _is_air_edge_candidate(f: FrameAssessment) -> bool:
                if f.defect_codes == (DefectCode.ALL_BLACK,):
                    return True
                return modality == "CT" and f.defect_codes == (DefectCode.UNIFORM_GRAY,)

            rail_count = sum(1 for f in frames if _is_air_edge_candidate(f) or DefectCode.ALL_WHITE in f.defect_codes)
            rail_fraction = rail_count / float(n_frames) if n_frames > 0 else 0.0

            # Eligible volumetric series: CT/MR/PT with >= 5 slices and <= 35% rail frames
            can_reclassify_edges = n_frames >= 5 and modality in _VOLUMETRIC_MODALITIES and rail_fraction <= 0.35

            leading_black = 0
            while leading_black < min(2, n_frames) and _is_air_edge_candidate(frames[leading_black]):
                leading_black += 1

            trailing_black = 0
            while trailing_black < min(2, n_frames - leading_black) and _is_air_edge_candidate(
                frames[n_frames - 1 - trailing_black]
            ):
                trailing_black += 1

            interior = frames[leading_black : n_frames - trailing_black]
            interior_has_good = any(f.gate_status == GateStatus.GOOD for f in interior)
            interior_has_black = any(_is_air_edge_candidate(f) for f in interior)

            for pos, (orig_idx, frame) in enumerate(sorted_entries):
                is_edge_black = pos < leading_black or pos >= (n_frames - trailing_black)
                if can_reclassify_edges and is_edge_black and interior_has_good and not interior_has_black:
                    edge_label = "leading" if pos < leading_black else "trailing"
                    merged_defects = (
                        (*frame.defect_codes, DefectCode.BOUNDARY_AIR_SLICE)
                        if DefectCode.BOUNDARY_AIR_SLICE not in frame.defect_codes
                        else frame.defect_codes
                    )
                    primary_label = frame.defect_codes[0].value if frame.defect_codes else DefectCode.ALL_BLACK.value
                    updated_by_index[orig_idx] = frame.model_copy(
                        update={
                            "gate_status": GateStatus.BAD,
                            "defect_codes": merged_defects,
                            "series_context_note": (
                                f"{primary_label} {edge_label} boundary air slice ({pos + 1}/{n_frames}) "
                                f"in {modality} series with GOOD interior slices."
                            ),
                            "remediation_hint": (
                                "Verify detector exposure or window/level bounds; edge slice may be air outside "
                                "scanned FOV—confirm anatomical coverage."
                            ),
                        }
                    )
                else:
                    note = frame.series_context_note
                    if (
                        n_frames >= 3
                        and rail_fraction > 0.30
                        and (DefectCode.ALL_BLACK in frame.defect_codes or DefectCode.ALL_WHITE in frame.defect_codes)
                    ):
                        note = f"Series-wide rail corruption ({rail_count}/{n_frames} slices ALL_BLACK/ALL_WHITE)."
                        updated_by_index[orig_idx] = frame.model_copy(update={"series_context_note": note})
                    else:
                        updated_by_index[orig_idx] = frame

        return tuple(updated_by_index[i] for i in range(len(assessments)))
