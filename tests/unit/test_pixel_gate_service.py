"""Unit tests for Stage 4 PixelDecoderService, ImageQualityGateService, and SeriesBoundaryAggregatorService."""

import io
from pathlib import Path

import gdcm
import numpy as np
import openjpeg
import pydicom
import pytest
from PIL import Image
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import (
    HTJ2K,
    JPEG2000,
    ExplicitVRLittleEndian,
    HTJ2KLossless,
    HTJ2KLosslessRPCL,
    JPEG2000Lossless,
    JPEGBaseline8Bit,
    JPEGExtended12Bit,
    JPEGLossless,
    JPEGLosslessSV1,
    JPEGLSLossless,
    JPEGLSNearLossless,
    RLELossless,
)

from gosmart_dck.model.pixel import DecodeStatus, DefectCode, FrameInput, GateStatus
from gosmart_dck.service.pixel_gate_service import (
    ImageQualityGateService,
    PixelDecoderService,
    SeriesBoundaryAggregatorService,
)


def _smooth_phantom(rows: int = 128, cols: int = 128) -> np.ndarray:
    y, x = np.ogrid[:rows, :cols]
    cy, cx = rows / 2.0, cols / 2.0
    r2 = (y - cy) ** 2 + (x - cx) ** 2
    img = np.clip(2000.0 * np.exp(-r2 / (2.0 * (rows / 4.0) ** 2)), 0.0, 4095.0)
    return img.astype(np.uint16)


def _transcode_via_gdcm(dataset: Dataset, gdcm_ts_type: int, tmp_path: Path, stem: str) -> Dataset:
    src = tmp_path / f"{stem}_in.dcm"
    dst = tmp_path / f"{stem}_out.dcm"
    dataset.save_as(src, enforce_file_format=True)

    reader = gdcm.ImageReader()
    reader.SetFileName(str(src))
    assert reader.Read()

    changer = gdcm.ImageChangeTransferSyntax()
    changer.SetTransferSyntax(gdcm.TransferSyntax(gdcm_ts_type))
    changer.SetInput(reader.GetImage())
    assert changer.Change()

    writer = gdcm.ImageWriter()
    writer.SetFileName(str(dst))
    writer.SetFile(reader.GetFile())
    writer.SetImage(changer.GetOutput())
    assert writer.Write()
    return pydicom.dcmread(dst)


def test_image_quality_gate_grayscale_and_structural_defects() -> None:
    gate = ImageQualityGateService()

    # 1. Clean anatomical-like phantom -> GOOD
    good = gate.evaluate_frame(FrameInput(image_id="good-1", pixels=_smooth_phantom(), bits_stored=12))
    assert good.gate_status == GateStatus.GOOD
    assert good.defect_codes == ()

    # 2. ALL_BLACK & MONOCHROME1 polarity inversion -> ALL_WHITE
    zeros = np.zeros((64, 64), dtype=np.uint16)
    black_res = gate.evaluate_frame(
        FrameInput(image_id="blk", pixels=zeros, bits_stored=12, photometric_interpretation="MONOCHROME2")
    )
    assert black_res.gate_status == GateStatus.BAD
    assert black_res.defect_codes == (DefectCode.ALL_BLACK,)

    mono1_res = gate.evaluate_frame(
        FrameInput(image_id="mono1", pixels=zeros, bits_stored=12, photometric_interpretation="MONOCHROME1")
    )
    assert mono1_res.defect_codes == (DefectCode.ALL_WHITE,)

    # 3. UNIFORM_GRAY
    flat_mid = np.full((64, 64), 1024, dtype=np.uint16)
    gray_res = gate.evaluate_frame(FrameInput(image_id="gray", pixels=flat_mid, bits_stored=12))
    assert gray_res.defect_codes == (DefectCode.UNIFORM_GRAY,)

    # 4. WHITE_NOISE (8-bit, 12-bit unsigned stored, 12-bit signed stored, and 16-bit overflow stream)
    rng = np.random.default_rng(42)
    noise = rng.integers(0, 256, size=(128, 128), dtype=np.uint8)
    noise_res = gate.evaluate_frame(FrameInput(image_id="noise", pixels=noise, bits_stored=8))
    assert DefectCode.WHITE_NOISE in noise_res.defect_codes

    noise_12u = rng.integers(0, 4096, size=(128, 128), dtype=np.uint16)
    noise_12u_res = gate.evaluate_frame(
        FrameInput(image_id="noise-12u", pixels=noise_12u, bits_allocated=16, bits_stored=12)
    )
    assert noise_12u_res.gate_status == GateStatus.BAD
    assert DefectCode.WHITE_NOISE in noise_12u_res.defect_codes
    assert noise_12u_res.metrics.msb_entropy is not None and noise_12u_res.metrics.msb_entropy > 7.2

    noise_12s = rng.integers(-2048, 2048, size=(128, 128), dtype=np.int16)
    noise_12s_res = gate.evaluate_frame(
        FrameInput(image_id="noise-12s", pixels=noise_12s, bits_allocated=16, bits_stored=12)
    )
    assert noise_12s_res.gate_status == GateStatus.BAD
    assert DefectCode.WHITE_NOISE in noise_12s_res.defect_codes

    noise_overflow = rng.integers(0, 65536, size=(128, 128), dtype=np.uint16)
    noise_overflow_res = gate.evaluate_frame(
        FrameInput(image_id="noise-ovf", pixels=noise_overflow, bits_allocated=16, bits_stored=12)
    )
    assert noise_overflow_res.gate_status == GateStatus.BAD
    assert DefectCode.WHITE_NOISE in noise_overflow_res.defect_codes

    # 5. HORIZONTAL_SYNC_ERROR (simulate row stride shear by +4 px per row on structured phantom)
    base = _smooth_phantom(128, 128).copy()
    base[:, 32:36] = 3500
    base[:, 88:92] = 3200
    sheared = np.vstack([np.roll(base[row_i], row_i * 4) for row_i in range(base.shape[0])])
    sync_res = gate.evaluate_frame(FrameInput(image_id="sync", pixels=sheared, bits_stored=12))
    assert DefectCode.HORIZONTAL_SYNC_ERROR in sync_res.defect_codes
    assert sync_res.metrics.row_shift_px == -4


def test_image_quality_gate_color_defects() -> None:
    gate = ImageQualityGateService()

    # 1. RGB_DECODED_AS_YBR (neon green background)
    neon = np.zeros((64, 64, 3), dtype=np.uint8)
    neon[:, :, 1] = 135
    neon[20:45, 20:45, :] = 200
    res_ybr = gate.evaluate_frame(FrameInput(image_id="ybr-double", pixels=neon, samples_per_pixel=3, bits_stored=8))
    assert DefectCode.RGB_DECODED_AS_YBR in res_ybr.defect_codes

    # 2. YBR_RAW_AS_RGB (teal background 0, 128, 128)
    teal = np.zeros((64, 64, 3), dtype=np.uint8)
    teal[:, :, 1] = 128
    teal[:, :, 2] = 128
    teal[20:45, 20:45, 0] = 180
    res_teal = gate.evaluate_frame(FrameInput(image_id="ybr-raw", pixels=teal, samples_per_pixel=3, bits_stored=8))
    assert DefectCode.YBR_RAW_AS_RGB in res_teal.defect_codes

    # 3. RGB_BGR_SWAP_SUSPECT on endoscopy modality 'ES' -> GateStatus.SUSPECT
    y, x = np.ogrid[:64, :64]
    grad = ((x + y) * 2).clip(40, 220).astype(np.uint8)
    bgr = np.stack([grad // 2, (grad * 0.7).astype(np.uint8), grad], axis=-1)
    res_swap = gate.evaluate_frame(
        FrameInput(image_id="bgr-es", modality="ES", pixels=bgr, samples_per_pixel=3, bits_stored=8)
    )
    assert res_swap.defect_codes == (DefectCode.RGB_BGR_SWAP_SUSPECT,)
    assert res_swap.gate_status == GateStatus.SUSPECT

    # 4. PLANAR_CONFIG_MISMATCH (uncorrelated R and G bands)
    y_grid, x_grid = np.mgrid[:64, :64]
    planar_bad = np.stack(
        [
            ((x_grid * 4) % 255).astype(np.uint8),
            ((y_grid * 4) % 255).astype(np.uint8),
            (((x_grid + y_grid) * 2) % 255).astype(np.uint8),
        ],
        axis=-1,
    )
    res_planar = gate.evaluate_frame(
        FrameInput(image_id="planar", pixels=planar_bad, samples_per_pixel=3, bits_stored=8)
    )
    assert DefectCode.PLANAR_CONFIG_MISMATCH in res_planar.defect_codes


def test_pixel_decoder_reports_all_compressed_transfer_syntaxes_available() -> None:
    supported = PixelDecoderService.available_transfer_syntaxes()
    expected = {
        str(ExplicitVRLittleEndian),
        str(RLELossless),
        str(JPEGBaseline8Bit),
        str(JPEGExtended12Bit),
        str(JPEGLossless),
        str(JPEGLosslessSV1),
        str(JPEGLSLossless),
        str(JPEGLSNearLossless),
        str(JPEG2000Lossless),
        str(JPEG2000),
        str(HTJ2KLossless),
        str(HTJ2KLosslessRPCL),
        str(HTJ2K),
    }
    missing = expected - supported
    assert not missing, f"Missing expected DICOM pixel decoders: {sorted(missing)}"


@pytest.mark.parametrize(
    ("label", "bits", "gdcm_ts", "expected_ts", "lossless"),
    [
        ("rle_lossless", 12, gdcm.TransferSyntax.RLELossless, str(RLELossless), True),
        ("jpeg_baseline", 8, gdcm.TransferSyntax.JPEGBaselineProcess1, str(JPEGBaseline8Bit), False),
        ("jpeg_lossless_sv1", 12, gdcm.TransferSyntax.JPEGLosslessProcess14_1, str(JPEGLosslessSV1), True),
        ("jpegls_lossless", 12, gdcm.TransferSyntax.JPEGLSLossless, str(JPEGLSLossless), True),
        ("jpegls_near_lossless", 12, gdcm.TransferSyntax.JPEGLSNearLossless, str(JPEGLSNearLossless), True),
        ("jpeg2000_lossless", 12, gdcm.TransferSyntax.JPEG2000Lossless, str(JPEG2000Lossless), True),
        ("jpeg2000_lossy", 12, gdcm.TransferSyntax.JPEG2000, str(JPEG2000), False),
    ],
)
def test_pixel_decoder_roundtrips_compressed_grayscale_transfer_syntaxes(
    tmp_path: Path,
    label: str,
    bits: int,
    gdcm_ts: int,
    expected_ts: str,
    lossless: bool,
) -> None:
    phantom_u16 = _smooth_phantom(64, 64)
    orig = (phantom_u16 >> 4).astype(np.uint8) if bits == 8 else phantom_u16

    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = f"1.2.3.4.{bits}"
    ds.SeriesInstanceUID = "1.2.3.400"
    ds.Modality = "CT"
    ds.Rows, ds.Columns = orig.shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8 if bits == 8 else 16
    ds.BitsStored = bits
    ds.HighBit = bits - 1
    ds.PixelRepresentation = 0
    ds.PixelData = orig.tobytes()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID

    compressed = _transcode_via_gdcm(ds, gdcm_ts, tmp_path, label)
    assert str(compressed.file_meta.TransferSyntaxUID) == expected_ts

    decoder = PixelDecoderService()
    gate = ImageQualityGateService()

    frames = list(decoder.iter_frames(compressed))
    assert len(frames) == 1
    assert not frames[0].pixels.flags.writeable
    if lossless:
        np.testing.assert_array_equal(frames[0].pixels, orig)

    assessments = decoder.decode_and_evaluate(compressed, gate)
    assert len(assessments) == 1
    assert assessments[0].decode_status == DecodeStatus.OK
    assert assessments[0].gate_status == GateStatus.GOOD
    assert assessments[0].defect_codes == ()
    assert assessments[0].transfer_syntax_uid == expected_ts


def test_pixel_decoder_roundtrips_color_jpeg2000_and_multiframe_jpeg_baseline() -> None:
    decoder = PixelDecoderService()
    gate = ImageQualityGateService()

    rows, cols = 64, 64
    y, x = np.ogrid[:rows, :cols]
    base = np.clip((x + y) * 1.8 + 20, 10, 235).astype(np.uint8)
    rgb = np.stack(
        [base, np.clip(base * 0.9, 10, 235).astype(np.uint8), np.clip(base * 0.85, 10, 235).astype(np.uint8)], axis=-1
    )

    # 1. Color JPEG 2000 Lossless (YBR_RCT) and Lossy (YBR_ICT)
    for idx, (ts, photo, ratios) in enumerate(
        [
            (JPEG2000Lossless, "YBR_RCT", None),
            (JPEG2000, "YBR_ICT", [5.0]),
        ],
        start=1,
    ):
        j2k_frame = openjpeg.encode(rgb, photometric_interpretation=1, use_mct=True, compression_ratios=ratios)
        ds_j2k = Dataset()
        ds_j2k.SOPInstanceUID = f"1.2.3.5.{idx}"
        ds_j2k.Modality = "US"
        ds_j2k.Rows, ds_j2k.Columns = rows, cols
        ds_j2k.SamplesPerPixel = 3
        ds_j2k.PlanarConfiguration = 0
        ds_j2k.PhotometricInterpretation = photo
        ds_j2k.BitsAllocated = ds_j2k.BitsStored = 8
        ds_j2k.HighBit = 7
        ds_j2k.PixelRepresentation = 0
        ds_j2k.PixelData = encapsulate([j2k_frame])
        ds_j2k.file_meta = FileMetaDataset()
        ds_j2k.file_meta.TransferSyntaxUID = ts

        assessments = decoder.decode_and_evaluate(ds_j2k, gate)
        assert len(assessments) == 1
        assert assessments[0].decode_status == DecodeStatus.OK
        assert assessments[0].gate_status == GateStatus.GOOD
        assert assessments[0].defect_codes == ()

    # 2. Multi-frame (3-frame) JPEG Baseline color cine loop (YBR_FULL_422)
    jpeg_frames: list[bytes] = []
    for offset in (0, 5, 10):
        buf = io.BytesIO()
        frame_rgb = np.clip(rgb.astype(np.int16) + offset, 0, 255).astype(np.uint8)
        Image.fromarray(frame_rgb, mode="RGB").save(buf, format="JPEG", quality=92, subsampling="4:2:2")
        jpeg_frames.append(buf.getvalue())

    ds_cine = Dataset()
    ds_cine.SOPInstanceUID = "1.2.3.5.3"
    ds_cine.Modality = "US"
    ds_cine.NumberOfFrames = 3
    ds_cine.Rows, ds_cine.Columns = rows, cols
    ds_cine.SamplesPerPixel = 3
    ds_cine.PlanarConfiguration = 0
    ds_cine.PhotometricInterpretation = "YBR_FULL_422"
    ds_cine.BitsAllocated = ds_cine.BitsStored = 8
    ds_cine.HighBit = 7
    ds_cine.PixelRepresentation = 0
    ds_cine.PixelData = encapsulate(jpeg_frames)
    ds_cine.file_meta = FileMetaDataset()
    ds_cine.file_meta.TransferSyntaxUID = JPEGBaseline8Bit

    cine_assessments = decoder.decode_and_evaluate(ds_cine, gate)
    assert len(cine_assessments) == 3
    assert [a.frame_index for a in cine_assessments] == [0, 1, 2]
    assert all(a.decode_status == DecodeStatus.OK for a in cine_assessments)
    assert all(a.gate_status == GateStatus.GOOD for a in cine_assessments)
    assert all(a.defect_codes == () for a in cine_assessments)


@pytest.mark.parametrize("bad_ts", [JPEGBaseline8Bit, JPEG2000Lossless, HTJ2KLossless])
def test_pixel_decoder_captures_corrupt_compressed_bitstreams(bad_ts: str) -> None:
    decoder = PixelDecoderService()
    gate = ImageQualityGateService()

    ds_bad = Dataset()
    ds_bad.SOPInstanceUID = "1.2.3.999"
    ds_bad.Rows = 32
    ds_bad.Columns = 32
    ds_bad.SamplesPerPixel = 1
    ds_bad.BitsAllocated = 8
    ds_bad.BitsStored = 8
    ds_bad.HighBit = 7
    ds_bad.PixelRepresentation = 0
    ds_bad.PhotometricInterpretation = "MONOCHROME2"
    ds_bad.PixelData = encapsulate([b"\xff\x4f\xff\x00corrupted_codestream"])
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = bad_ts
    ds_bad.file_meta = meta

    assessments = decoder.decode_and_evaluate(ds_bad, gate)
    assert len(assessments) == 1
    assert assessments[0].decode_status == DecodeStatus.ERROR
    assert assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.DECODE_FAILURE in assessments[0].defect_codes


def test_pixel_decoder_captures_stride_mismatch() -> None:
    decoder = PixelDecoderService()
    gate = ImageQualityGateService()

    # Uncompressed buffer with extra row-stride padding bytes -> DIMENSION_MISMATCH
    ds_stride = Dataset()
    ds_stride.SOPInstanceUID = "1.2.3.998"
    ds_stride.Rows = 16
    ds_stride.Columns = 15  # 15 bytes/row, padded to 16-byte alignment -> 256 bytes instead of 240
    ds_stride.SamplesPerPixel = 1
    ds_stride.BitsAllocated = 8
    ds_stride.BitsStored = 8
    ds_stride.HighBit = 7
    ds_stride.PixelRepresentation = 0
    ds_stride.PhotometricInterpretation = "MONOCHROME2"
    ds_stride.PixelData = bytes(16 * 16)
    meta2 = FileMetaDataset()
    meta2.TransferSyntaxUID = ExplicitVRLittleEndian
    ds_stride.file_meta = meta2

    stride_assessments = decoder.decode_and_evaluate(ds_stride, gate)
    assert len(stride_assessments) == 1
    assert DefectCode.DIMENSION_MISMATCH in stride_assessments[0].defect_codes


def test_series_boundary_aggregator_reclassifies_ct_edge_air_slices() -> None:
    gate = ImageQualityGateService()
    aggregator = SeriesBoundaryAggregatorService()

    zeros = np.zeros((64, 64), dtype=np.uint16)
    phantom = _smooth_phantom(64, 64)

    raw_frames = []
    for idx in range(1, 7):
        px = zeros if idx in (1, 6) else phantom
        raw_frames.append(
            gate.evaluate_frame(
                FrameInput(
                    image_id=f"1.2.3.{idx}",
                    series_uid="1.2.3.100",
                    modality="CT",
                    instance_number=idx,
                    pixels=px,
                    bits_stored=12,
                )
            )
        )

    aggregated = aggregator.aggregate(raw_frames)
    assert aggregated[0].defect_codes == (DefectCode.BOUNDARY_AIR_SLICE, DefectCode.ALL_BLACK)
    assert aggregated[0].gate_status == GateStatus.SUSPECT
    assert aggregated[0].series_context_note is not None and "is ALL_BLACK" in aggregated[0].series_context_note
    assert aggregated[5].defect_codes == (DefectCode.BOUNDARY_AIR_SLICE, DefectCode.ALL_BLACK)
    assert aggregated[5].gate_status == GateStatus.SUSPECT
    assert all(f.gate_status == GateStatus.GOOD for f in aggregated[1:5])

    summary = gate.summarize(aggregated)
    assert summary.total_evaluated == 6
    assert summary.good_count == 4
    assert summary.suspect_count == 2
    assert summary.bad_count == 0
