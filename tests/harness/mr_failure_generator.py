"""Controlled MR DICOM failure corpus generator derived read-only from tests/assets/sample-mr/.

Generates persistent, self-describing defective DICOM instances and multi-slice series plus
`manifest.json` under `./tmp/dicom-failure-fixtures/` (never auto-deleting output or mutating sources).
"""

import argparse
import hashlib
import json
import sys
import warnings
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import numpy as np
import pydicom
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.filebase import DicomBytesIO
from pydicom.filewriter import write_dataset
from pydicom.sequence import Sequence as DicomSequence
from pydicom.uid import JPEGBaseline8Bit

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_SAMPLE_MR_DIR: Final[Path] = _REPO_ROOT / "tests" / "assets" / "sample-mr"
DEFAULT_OUTPUT_DIR: Final[Path] = _REPO_ROOT / "tmp" / "dicom-failure-fixtures"
_UID_PREFIX: Final[str] = "1.2.826.0.1.3680043.8.498.7700"
_SERIES_UID_PREFIX: Final[str] = "1.2.826.0.1.3680043.8.498.7701"
_SOURCE_FILES: Final[tuple[str, ...]] = ("IM_0001.dcm", "IM_0002.dcm", "IM_0003.dcm")


@dataclass(frozen=True, slots=True)
class FailureFixtureSpec:
    """Machine-readable specification and verification expectations for a single generated fixture."""

    scenario_id: str
    tier: str
    category: str
    relative_path: str
    is_series_dir: bool
    source_files: tuple[str, ...]
    sop_instance_uids: tuple[str, ...]
    mutation_summary: str
    expected_stage: str
    expected_codes: tuple[str, ...]
    expected_live_notes: str = ""


@dataclass(frozen=True, slots=True)
class GenerationManifest:
    """Complete manifest describing source asset digests and all generated failure fixtures."""

    generated_at: str
    source_dir: str
    output_dir: str
    source_sha256: dict[str, str]
    fixtures: tuple[FailureFixtureSpec, ...]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_source_hashes(sample_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name in _SOURCE_FILES:
        src_path = sample_dir / name
        if not src_path.is_file():
            raise FileNotFoundError(f"Required sample-mr baseline file not found: {src_path}")
        hashes[name] = _sha256_file(src_path)
    return hashes


def _load_clean_base(sample_path: Path, *, sop_uid: str) -> FileDataset:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ds = pydicom.dcmread(sample_path)
    ds.SOPInstanceUID = sop_uid
    if getattr(ds, "file_meta", None) is not None:
        ds.file_meta.MediaStorageSOPInstanceUID = sop_uid
    return ds


def _write_part10(ds: FileDataset, out_path: Path, *, write_like_original: bool = False) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pydicom.dcmwrite(
            out_path,
            ds,
            enforce_file_format=not write_like_original,
            write_like_original=write_like_original,
        )


def _write_headerless(ds: FileDataset, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ds.file_meta = FileMetaDataset()
    bio = DicomBytesIO()
    bio.is_little_endian = True
    bio.is_implicit_VR = False
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        write_dataset(bio, ds)
    out_path.write_bytes(bio.parent.getvalue())


def _safe_delete(ds: Dataset, *tags: int) -> None:
    for tag in tags:
        if tag in ds:
            del ds[tag]


def _make_uid(index: int) -> str:
    return f"{_UID_PREFIX}.{index}"


def _build_all_white_pixels(ds: FileDataset) -> bytes:
    arr = np.full((int(ds.Rows), int(ds.Columns)), 4095, dtype=np.uint16)
    return arr.tobytes()


def _build_all_black_pixels(ds: FileDataset) -> bytes:
    arr = np.zeros((int(ds.Rows), int(ds.Columns)), dtype=np.uint16)
    return arr.tobytes()


def generate_mr_failure_corpus(
    *,
    sample_dir: Path = DEFAULT_SAMPLE_MR_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> GenerationManifest:
    """Generate all Core and Extended MR failure fixtures and manifest.json without mutating source files."""
    resolved_sample = sample_dir.expanduser().resolve()
    resolved_output = output_dir.expanduser().resolve()
    resolved_output.mkdir(parents=True, exist_ok=True)

    source_hashes_before = _snapshot_source_hashes(resolved_sample)
    im1 = resolved_sample / "IM_0001.dcm"
    im2 = resolved_sample / "IM_0002.dcm"
    im3 = resolved_sample / "IM_0003.dcm"

    specs: list[FailureFixtureSpec] = []
    uid_counter = 1

    def next_uid() -> str:
        nonlocal uid_counter
        uid = _make_uid(uid_counter)
        uid_counter += 1
        return uid

    def emit_single(
        *,
        scenario_id: str,
        tier: str,
        category: str,
        filename: str,
        source_path: Path,
        mutate_fn: Callable[[FileDataset], None],
        mutation_summary: str,
        expected_stage: str,
        expected_codes: tuple[str, ...],
        expected_live_notes: str = "",
        write_like_original: bool = False,
        headerless: bool = False,
    ) -> None:
        sop_uid = next_uid()
        ds = _load_clean_base(source_path, sop_uid=sop_uid)
        mutate_fn(ds)
        dest = resolved_output / filename
        if headerless:
            _write_headerless(ds, dest)
        else:
            _write_part10(ds, dest, write_like_original=write_like_original)
        specs.append(
            FailureFixtureSpec(
                scenario_id=scenario_id,
                tier=tier,
                category=category,
                relative_path=filename,
                is_series_dir=False,
                source_files=(source_path.name,),
                sop_instance_uids=(sop_uid,),
                mutation_summary=mutation_summary,
                expected_stage=expected_stage,
                expected_codes=expected_codes,
                expected_live_notes=expected_live_notes,
            )
        )

    # ------------------------------------------------------------------
    # CORE SCENARIOS (Section 4.1 of docs/design-notes-informal/failure_verifications.md)
    # ------------------------------------------------------------------

    # A. Module & IOD Level
    def _mut_mod01(ds: FileDataset) -> None:
        _safe_delete(ds, 0x00200052, 0x00201040)

    emit_single(
        scenario_id="MOD-01",
        tier="core",
        category="module",
        filename="core_01_mod01_missing_module_frame_of_reference.dcm",
        source_path=im1,
        mutate_fn=_mut_mod01,
        mutation_summary="Removed all Frame of Reference module tags: (0020,0052) FrameOfReferenceUID and (0020,1040).",
        expected_stage="Stage 2 (IOD) & Stage 3 (Element)",
        expected_codes=("MISSING_MANDATORY_MODULE", "MISSING_TYPE_1", "MISSING_TYPE_2"),
    )

    emit_single(
        scenario_id="MOD-02",
        tier="core",
        category="module",
        filename="core_02_mod02_missing_type1_scanning_sequence.dcm",
        source_path=im1,
        mutate_fn=lambda ds: _safe_delete(ds, 0x00180020),
        mutation_summary="Deleted Type 1 (0018,0020) ScanningSequence from MR Image module.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_1",),
    )

    def _mut_mod03(ds: FileDataset) -> None:
        ds[0x00180020] = DataElement(0x00180020, "CS", "")

    emit_single(
        scenario_id="MOD-03",
        tier="core",
        category="module",
        filename="core_03_mod03_empty_type1_scanning_sequence.dcm",
        source_path=im1,
        mutate_fn=_mut_mod03,
        mutation_summary="Set Type 1 (0018,0020) ScanningSequence to zero-length empty string.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("EMPTY_TYPE_1_VALUE",),
    )

    def _mut_mod04(ds: FileDataset) -> None:
        # 1. Trigger MR Image Type 2C (0018,0082) InversionTime via ScanningSequence='IR' and omit it
        ds.ScanningSequence = "IR"
        _safe_delete(ds, 0x00180082)
        # 2. Populate Conditional module Contrast/Bolus via (0018,1040) while omitting Type 2 (0018,0010)
        ds.ContrastBolusRoute = "IV"
        _safe_delete(ds, 0x00180010)

    emit_single(
        scenario_id="MOD-04",
        tier="core",
        category="module",
        filename="core_04_mod04_missing_conditional_contrast_elements.dcm",
        source_path=im1,
        mutate_fn=_mut_mod04,
        mutation_summary=(
            "Set (0018,0020) ScanningSequence='IR' while omitting Type 2C (0018,0082) InversionTime, and populated "
            "Conditional Contrast/Bolus module with (0018,1040) ContrastBolusRoute='IV' while omitting required "
            "Type 2 (0018,0010) ContrastBolusAgent."
        ),
        expected_stage="Stage 2 (IOD) & Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_2C", "MISSING_TYPE_2"),
        expected_live_notes=(
            "Stage 2 flags Contrast/Bolus FAIL (partially populated conditional module missing Type 2); "
            "Stage 3 flags MISSING_TYPE_2C on (0018,0082) InversionTime and MISSING_TYPE_2 on (0018,0010)."
        ),
    )

    def _mut_mod05a(ds: FileDataset) -> None:
        if 0x00281050 not in ds or ds[0x00281050].is_empty:
            ds.WindowCenter = "1070"
        _safe_delete(ds, 0x00281051)

    emit_single(
        scenario_id="MOD-05a",
        tier="core",
        category="module",
        filename="core_05a_mod05_type1c_met_absent.dcm",
        source_path=im1,
        mutate_fn=_mut_mod05a,
        mutation_summary=(
            "Kept (0028,1050) WindowCenter populated and omitted Type 1C (0028,1051) WindowWidth "
            "(VOI LUT condition MET)."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_1C",),
        expected_live_notes=(
            "VOI LUT Type 1C (0028,1051) WindowWidth structured condition (TAG_PRESENT 00281050) evaluates "
            "MET -> FAIL (MISSING_TYPE_1C)."
        ),
    )

    def _mut_mod05b(ds: FileDataset) -> None:
        if 0x00281050 not in ds or ds[0x00281050].is_empty:
            ds.WindowCenter = "1070"
        ds[0x00281051] = DataElement(0x00281051, "DS", "")

    emit_single(
        scenario_id="MOD-05b",
        tier="core",
        category="module",
        filename="core_05b_mod05_type1c_met_empty.dcm",
        source_path=im1,
        mutate_fn=_mut_mod05b,
        mutation_summary=(
            "Kept (0028,1050) WindowCenter populated and set Type 1C (0028,1051) WindowWidth to empty string "
            "(VOI LUT condition MET)."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("EMPTY_TYPE_1_VALUE",),
        expected_live_notes=(
            "VOI LUT Type 1C (0028,1051) WindowWidth structured condition (TAG_PRESENT 00281050) evaluates "
            "MET with zero-length value -> FAIL (EMPTY_TYPE_1_VALUE)."
        ),
    )

    def _mut_mod05c(ds: FileDataset) -> None:
        _safe_delete(ds, 0x00281050, 0x00281051)
        lut_item = Dataset()
        lut_item[0x00283002] = DataElement(0x00283002, "US", [256, 0, 8])
        lut_item[0x00283006] = DataElement(0x00283006, "OW", bytes(512))
        ds.VOILUTSequence = DicomSequence([lut_item])

    emit_single(
        scenario_id="MOD-05c",
        tier="core",
        category="module",
        filename="core_05c_mod05_type1c_not_met_control.dcm",
        source_path=im1,
        mutate_fn=_mut_mod05c,
        mutation_summary=(
            "Control case: omitted (0028,1050) WindowCenter and (0028,1051) WindowWidth while populating valid "
            "(0028,3010) VOILUTSequence so WindowWidth/WindowCenter Type 1C conditions evaluate NOT_MET."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=(),
        expected_live_notes=(
            "Passes cleanly: (0028,1050) WindowCenter and (0028,1051) WindowWidth evaluate NOT_MET while "
            "(0028,3010) VOILUTSequence evaluates MET and is valid."
        ),
    )

    emit_single(
        scenario_id="MOD-06a",
        tier="core",
        category="module",
        filename="core_06a_mod06_missing_type2_study_date.dcm",
        source_path=im1,
        mutate_fn=lambda ds: _safe_delete(ds, 0x00080020),
        mutation_summary="Deleted Type 2 element (0008,0020) StudyDate from General Study module.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_2",),
    )

    def _mut_mod06b(ds: FileDataset) -> None:
        ds[0x00080020] = DataElement(0x00080020, "DA", "")

    emit_single(
        scenario_id="MOD-06b",
        tier="core",
        category="module",
        filename="core_06b_mod06_empty_type2_study_date_control.dcm",
        source_path=im1,
        mutate_fn=_mut_mod06b,
        mutation_summary="Control case: Type 2 element (0008,0020) StudyDate present with zero-length value.",
        expected_stage="Stage 3 (Element)",
        expected_codes=(),
        expected_live_notes=(
            "Passes with explicit element.csv finding_detail: 'Present with zero-length value (permitted for Type 2).'"
        ),
    )

    # B. Data Element Level
    def _mut_elm01(ds: FileDataset) -> None:
        ds[0x00080020] = DataElement(0x00080020, "SH", "20110101")

    emit_single(
        scenario_id="ELM-01",
        tier="core",
        category="element",
        filename="core_07_elm01_vr_mismatch_study_date_sh.dcm",
        source_path=im1,
        mutate_fn=_mut_elm01,
        mutation_summary="Rewrote Explicit VR of (0008,0020) StudyDate from normative 'DA' to 'SH'.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("VR_MISMATCH",),
    )

    def _mut_elm02(ds: FileDataset) -> None:
        ds[0x00200032] = DataElement(0x00200032, "DS", ["-187.77", "-137.25"])

    emit_single(
        scenario_id="ELM-02",
        tier="core",
        category="element",
        filename="core_08_elm02_vm_under_min_image_position.dcm",
        source_path=im1,
        mutate_fn=_mut_elm02,
        mutation_summary="Set (0020,0032) ImagePositionPatient (VM='3') to 2 values (VM=2).",
        expected_stage="Stage 3 (Element)",
        expected_codes=("VM_MISMATCH",),
    )

    def _mut_elm03(ds: FileDataset) -> None:
        ds[0x00080060] = DataElement(0x00080060, "CS", ["MR", "CT"])

    emit_single(
        scenario_id="ELM-03",
        tier="core",
        category="element",
        filename="core_09_elm03_vm_over_max_modality.dcm",
        source_path=im1,
        mutate_fn=_mut_elm03,
        mutation_summary="Set (0008,0060) Modality (VM='1') to 2 values ['MR', 'CT'] (VM=2).",
        expected_stage="Stage 3 (Element)",
        expected_codes=("VM_MISMATCH",),
    )

    def _mut_elm04a(ds: FileDataset) -> None:
        ds[0x00100010] = DataElement(0x00100010, "PN", "SYNTHETICTEST")

    emit_single(
        scenario_id="ELM-04a",
        tier="core",
        category="element",
        filename="core_10a_elm04_pn_missing_full_name.dcm",
        source_path=im1,
        mutate_fn=_mut_elm04a,
        mutation_summary="Set (0010,0010) PatientName to single token without Family^Given or Ideographic/Phonetic.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("PN_MISSING_FULL_NAME", "PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"),
        expected_live_notes=(
            "Under policy=standard, records INFO[PN_EXTENDED_CHECK_SKIPPED] in element.csv and emits "
            "info[PN_EXTENDED_CHECK_SKIPPED]; under --patient-name-policy strict (or "
            "GOSMART_DCK_PATIENT_NAME_POLICY=strict), emits all 3 PN errors."
        ),
    )

    def _mut_elm04b(ds: FileDataset) -> None:
        ds[0x00100010] = DataElement(0x00100010, "PN", "TestFamily^TestGiven")

    emit_single(
        scenario_id="ELM-04b",
        tier="core",
        category="element",
        filename="core_10b_elm04_pn_missing_ideographic_phonetic.dcm",
        source_path=im1,
        mutate_fn=_mut_elm04b,
        mutation_summary="Set (0010,0010) PatientName to Alphabetic Family^Given only without Ideographic/Phonetic.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"),
        expected_live_notes=(
            "Under policy=standard, records INFO[PN_EXTENDED_CHECK_SKIPPED] in element.csv and emits "
            "info[PN_EXTENDED_CHECK_SKIPPED]; under --patient-name-policy strict (or "
            "GOSMART_DCK_PATIENT_NAME_POLICY=strict), fails missing groups."
        ),
    )

    def _mut_elm04c(ds: FileDataset) -> None:
        ds.SpecificCharacterSet = "ISO_IR 192"
        ds[0x00100010] = DataElement(0x00100010, "PN", "TestFamily^TestGiven=試験^太郎")

    emit_single(
        scenario_id="ELM-04c",
        tier="core",
        category="element",
        filename="core_10c_elm04_pn_missing_phonetic.dcm",
        source_path=im1,
        mutate_fn=_mut_elm04c,
        mutation_summary="Set (0010,0010) PatientName to Alphabetic=Ideographic without Phonetic group.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("PN_MISSING_PHONETIC_GROUP",),
        expected_live_notes=(
            "Under policy=standard, records INFO[PN_EXTENDED_CHECK_SKIPPED] in element.csv and emits "
            "info[PN_EXTENDED_CHECK_SKIPPED]; under --patient-name-policy strict (or "
            "GOSMART_DCK_PATIENT_NAME_POLICY=strict), fails phonetic group."
        ),
    )

    def _mut_elm04d(ds: FileDataset) -> None:
        ds[0x00100010] = DataElement(0x00100010, "PN", "Fam^Giv^Mid^Pre^Suf^Extra=G2=G3=G4")

    emit_single(
        scenario_id="ELM-04d",
        tier="core",
        category="element",
        filename="core_10d_elm04_pn_ps35_syntax_violation.dcm",
        source_path=im1,
        mutate_fn=_mut_elm04d,
        mutation_summary="Set (0010,0010) PatientName with >3 '=' groups and >5 '^' components (PS3.5 violation).",
        expected_stage="Stage 3 (Element)",
        expected_codes=("PN_TOO_MANY_GROUPS", "PN_TOO_MANY_COMPONENTS"),
    )

    # C. Sequence Level (Logical Completeness)
    def _mut_seq01(ds: FileDataset) -> None:
        if 0x00081110 in ds and isinstance(ds[0x00081110].value, DicomSequence) and len(ds[0x00081110].value) > 0:
            _safe_delete(ds[0x00081110].value[0], 0x00081155)

    emit_single(
        scenario_id="SEQ-01",
        tier="core",
        category="sequence",
        filename="core_11_seq01_incomplete_referenced_study_item.dcm",
        source_path=im1,
        mutate_fn=_mut_seq01,
        mutation_summary="Removed required Type 1 (0008,1155) ReferencedSOPInstanceUID from 00081110[0].",
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_1",),
    )

    def _mut_seq02(ds: FileDataset) -> None:
        item = Dataset()
        item.CodeValue = "MRBRAIN"
        ds.ProcedureCodeSequence = DicomSequence([item])

    emit_single(
        scenario_id="SEQ-02",
        tier="core",
        category="sequence",
        filename="core_12_seq02_incomplete_procedure_code_item.dcm",
        source_path=im1,
        mutate_fn=_mut_seq02,
        mutation_summary=(
            "Populated (0008,1032) ProcedureCodeSequence[0] with CodeValue only, omitting CodeMeaning (0008,0104) "
            "and CodingSchemeDesignator (0008,0102)."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_1",),
    )

    def _mut_seq03(ds: FileDataset) -> None:
        item = Dataset()
        item.PersonIdentificationCodeSequence = DicomSequence([])
        ds.ReferringPhysicianIdentificationSequence = DicomSequence([item])

    emit_single(
        scenario_id="SEQ-03",
        tier="core",
        category="sequence",
        filename="core_13_seq03_empty_required_person_id_seq.dcm",
        source_path=im1,
        mutate_fn=_mut_seq03,
        mutation_summary=(
            "Populated (0008,0096) ReferringPhysicianIdentificationSequence[0] with empty Type 1 sequence "
            "(0040,1101) PersonIdentificationCodeSequence = []."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("EMPTY_TYPE_1_VALUE",),
    )

    # D. Pixel & Frame Quality Level
    def _mut_pix01(ds: FileDataset) -> None:
        ds.PixelData = _build_all_white_pixels(ds)

    emit_single(
        scenario_id="PIX-01",
        tier="core",
        category="pixel",
        filename="core_14_pix01_all_white_monochrome2.dcm",
        source_path=im1,
        mutate_fn=_mut_pix01,
        mutation_summary="Filled PixelData with uniform high-rail 4095 for 12-bit stored MONOCHROME2.",
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("ALL_WHITE",),
    )

    def _mut_pix02(ds: FileDataset) -> None:
        ds.PixelData = _build_all_black_pixels(ds)

    emit_single(
        scenario_id="PIX-02",
        tier="core",
        category="pixel",
        filename="core_15_pix02_all_black_monochrome2.dcm",
        source_path=im1,
        mutate_fn=_mut_pix02,
        mutation_summary="Filled PixelData with uniform zeros (0) for MONOCHROME2.",
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("ALL_BLACK",),
    )

    def _mut_pix03(ds: FileDataset) -> None:
        ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
        corrupt_fragment = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01CORRUPTED_TRUNCATED"
        ds[0x7FE00010] = DataElement(0x7FE00010, "OB", encapsulate([corrupt_fragment]))

    emit_single(
        scenario_id="PIX-03",
        tier="core",
        category="pixel",
        filename="core_16_pix03_uncompress_error_corrupt_jpeg.dcm",
        source_path=im1,
        mutate_fn=_mut_pix03,
        mutation_summary=(
            "Set TransferSyntaxUID to JPEG Baseline (1.2.840.10008.1.2.4.50) with truncated encapsulated fragment."
        ),
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("DECODE_FAILURE",),
        write_like_original=True,
    )

    # ------------------------------------------------------------------
    # EXTENDED SCENARIOS (Section 4.2 of docs/design-notes-informal/failure_verifications.md)
    # ------------------------------------------------------------------

    # Stage 1: Part-10
    emit_single(
        scenario_id="P10-01",
        tier="extended",
        category="part10",
        filename="ext_01_p10_01_headerless_missing_preamble.dcm",
        source_path=im1,
        mutate_fn=lambda _ds: None,
        mutation_summary="Wrote raw dataset stream without 128-byte Part-10 preamble or 'DICM' magic prefix.",
        expected_stage="Stage 1 (Part-10)",
        expected_codes=("MISSING_PART10_PREAMBLE", "MISSING_FILE_META_HEADER"),
        headerless=True,
    )

    def _mut_p10_02(ds: FileDataset) -> None:
        ds.file_meta.MediaStorageSOPInstanceUID = f"{_UID_PREFIX}.999902"

    emit_single(
        scenario_id="P10-02",
        tier="extended",
        category="part10",
        filename="ext_02_p10_02_meta_sop_uid_mismatch.dcm",
        source_path=im1,
        mutate_fn=_mut_p10_02,
        mutation_summary="Mismatched Group 0002 MediaStorageSOPInstanceUID vs dataset (0008,0018) SOPInstanceUID.",
        expected_stage="Stage 1 (Part-10)",
        expected_codes=("MEDIA_STORAGE_SOP_INSTANCE_MISMATCH",),
        write_like_original=True,
    )

    def _mut_p10_03(ds: FileDataset) -> None:
        _safe_delete(ds.file_meta, 0x00020012)

    emit_single(
        scenario_id="P10-03",
        tier="extended",
        category="part10",
        filename="ext_03_p10_03_missing_meta_implementation_uid.dcm",
        source_path=im1,
        mutate_fn=_mut_p10_03,
        mutation_summary="Deleted required Group 0002 (0002,0012) ImplementationClassUID from file_meta.",
        expected_stage="Stage 1 (Part-10)",
        expected_codes=("MISSING_REQUIRED_META_TAG",),
        write_like_original=True,
    )

    # Stage 2: IOD
    def _mut_iod01(ds: FileDataset) -> None:
        bad_sop_class = "1.2.826.0.1.3680043.8.498.999999.1"
        ds.SOPClassUID = bad_sop_class
        ds.file_meta.MediaStorageSOPClassUID = bad_sop_class

    emit_single(
        scenario_id="IOD-01",
        tier="extended",
        category="iod",
        filename="ext_04_iod01_unrecognized_sop_class_uid.dcm",
        source_path=im1,
        mutate_fn=_mut_iod01,
        mutation_summary="Replaced SOPClassUID & MediaStorageSOPClassUID with unrecognized fabricated UID.",
        expected_stage="Stage 2 (IOD)",
        expected_codes=("UNRECOGNIZED_SOP_CLASS",),
    )

    def _mut_iod02(ds: FileDataset) -> None:
        # Populate optional Clinical Trial Subject via Type 3 tag while omitting Type 1 tags (0012,0010)/(0012,0020)
        ds.IssuerOfClinicalTrialProtocolID = "GOSMART-TRIAL"
        _safe_delete(ds, 0x00120010, 0x00120020, 0x00120021)

    emit_single(
        scenario_id="IOD-02",
        tier="extended",
        category="iod",
        filename="ext_05_iod02_partial_optional_clinical_trial_subject.dcm",
        source_path=im1,
        mutate_fn=_mut_iod02,
        mutation_summary=(
            "Partially populated optional Clinical Trial Subject module via (0012,0022) without required Type 1 "
            "(0012,0010) and (0012,0020)."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("MISSING_TYPE_1", "MISSING_TYPE_2"),
    )

    # Stage 3: Element Extended
    def _mut_elm05(ds: FileDataset) -> None:
        ds[0x00080020] = DataElement(0x00080020, "DA", "20261345")
        ds[0x00080030] = DataElement(0x00080030, "TM", "259999")
        ds[0x00101010] = DataElement(0x00101010, "AS", "067X")
        ds[0x00080060] = DataElement(0x00080060, "CS", "mr")
        ds[0x0020000D] = DataElement(0x0020000D, "UI", "1.2.0840.1")

    emit_single(
        scenario_id="ELM-05",
        tier="extended",
        category="element",
        filename="ext_06_elm05_vr_lexical_format_errors.dcm",
        source_path=im1,
        mutate_fn=_mut_elm05,
        mutation_summary=(
            "Injected invalid DA ('20261345'), TM ('259999'), AS ('067X'), CS ('mr'), and UI ('1.2.0840.1')."
        ),
        expected_stage="Stage 3 (Element)",
        expected_codes=("INVALID_VR_FORMAT", "INVALID_UID_FORMAT"),
    )

    def _mut_elm06(ds: FileDataset) -> None:
        ds[0x00080050] = DataElement(0x00080050, "SH", "A" * 24)

    emit_single(
        scenario_id="ELM-06",
        tier="extended",
        category="element",
        filename="ext_07_elm06_max_vr_length_exceeded.dcm",
        source_path=im1,
        mutate_fn=_mut_elm06,
        mutation_summary="Set (0008,0050) AccessionNumber (VR='SH', max 16) to 24 characters.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("MAX_LENGTH_EXCEEDED",),
    )

    def _mut_elm07(ds: FileDataset) -> None:
        ds[0x00100040] = DataElement(0x00100040, "CS", "X")

    emit_single(
        scenario_id="ELM-07",
        tier="extended",
        category="element",
        filename="ext_08_elm07_enumerated_value_patient_sex.dcm",
        source_path=im1,
        mutate_fn=_mut_elm07,
        mutation_summary="Set (0010,0040) PatientSex='X' outside Enumerated Values ['F', 'M', 'O'].",
        expected_stage="Stage 3 (Element)",
        expected_codes=("ENUMERATED_VALUE_VIOLATION",),
        expected_live_notes=(
            "Live ds.gosmart.health provides PatientSex Enumerated Values ['M', 'F', 'O'] in the Patient module "
            "ElementRequirementSpec.description; triggers ENUMERATED_VALUE_VIOLATION (FAIL) in element.csv and logs."
        ),
    )

    def _mut_elm08(ds: FileDataset) -> None:
        ds[0x00181620] = DataElement(0x00181620, "IS", ["10", "20", "30"])

    emit_single(
        scenario_id="ELM-08",
        tier="extended",
        category="element",
        filename="ext_09_elm08_step_vm_2_2n_odd_count.dcm",
        source_path=im1,
        mutate_fn=_mut_elm08,
        mutation_summary="Added (0018,1620) VerticesOfThePolygonalShutter (VM='2-2n') with 3 items.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("VM_MISMATCH",),
    )

    emit_single(
        scenario_id="ELM-09",
        tier="extended",
        category="element",
        filename="ext_10_elm09_unreserved_private_tag.dcm",
        source_path=im1,
        mutate_fn=lambda ds: _safe_delete(ds, 0x20010010),
        mutation_summary="Deleted Private Creator (2001,0010) while retaining Philips private data tags (2001,10xx).",
        expected_stage="Stage 3 (Element)",
        expected_codes=("PRIVATE_TAG_UNRESERVED",),
    )

    def _mut_elm10(ds: FileDataset) -> None:
        ds[0x00180060] = DataElement(0x00180060, "DS", "120")

    emit_single(
        scenario_id="ELM-10",
        tier="extended",
        category="element",
        filename="ext_11_elm10_standard_tag_outside_mr_ciod.dcm",
        source_path=im1,
        mutate_fn=_mut_elm10,
        mutation_summary="Injected CT standard element (0018,0060) KVP='120' outside MR Image CIOD.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("STANDARD_ELEMENT_NOT_IN_IOD",),
    )

    def _mut_elm11(ds: FileDataset) -> None:
        ds.SpecificCharacterSet = "ISO_IR 192"
        ds[0x00081030] = DataElement(0x00081030, "LO", b"\xff\xfe\xfd ")

    emit_single(
        scenario_id="ELM-11",
        tier="extended",
        category="element",
        filename="ext_12_elm11_charset_decode_error.dcm",
        source_path=im1,
        mutate_fn=_mut_elm11,
        mutation_summary="Set SpecificCharacterSet='ISO_IR 192' (UTF-8) with invalid UTF-8 bytes in StudyDescription.",
        expected_stage="Stage 3 (Element)",
        expected_codes=("CHARSET_DECODE_ERROR",),
    )

    # Stage 4: Pixels Extended
    def _mut_pix04(ds: FileDataset) -> None:
        arr = np.full((int(ds.Rows), int(ds.Columns)), 2048, dtype=np.uint16)
        ds.PixelData = arr.tobytes()

    emit_single(
        scenario_id="PIX-04",
        tier="extended",
        category="pixel",
        filename="ext_13_pix04_uniform_gray.dcm",
        source_path=im1,
        mutate_fn=_mut_pix04,
        mutation_summary="Replaced PixelData with constant mid-gray intensity (2048).",
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("UNIFORM_GRAY",),
    )

    def _mut_pix05(ds: FileDataset) -> None:
        rng = np.random.default_rng(42)
        noise = rng.integers(0, 4096, size=(int(ds.Rows), int(ds.Columns)), dtype=np.uint16)
        ds.PixelData = noise.tobytes()
        slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
        intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
        full_width = max(round(4095.0 * slope), 1)
        full_center = round(intercept + full_width / 2.0)
        ds.WindowCenter = str(full_center)
        ds.WindowWidth = str(full_width)

    emit_single(
        scenario_id="PIX-05",
        tier="extended",
        category="pixel",
        filename="ext_14_pix05_white_noise.dcm",
        source_path=im1,
        mutate_fn=_mut_pix05,
        mutation_summary=(
            "Replaced PixelData with 12-bit uniform random noise (BitsStored=12, HighBit=11, "
            "full-range WindowCenter/WindowWidth)."
        ),
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("WHITE_NOISE",),
    )

    def _mut_pix06(ds: FileDataset) -> None:
        arr = ds.pixel_array.copy()
        arr[:, 100:104] = 3500
        arr[:, 320:324] = 3200
        sheared = np.vstack([np.roll(arr[r], r * 4) for r in range(arr.shape[0])])
        ds.PixelData = sheared.astype(np.uint16).tobytes()

    emit_single(
        scenario_id="PIX-06",
        tier="extended",
        category="pixel",
        filename="ext_15_pix06_horizontal_sync_skew.dcm",
        source_path=im1,
        mutate_fn=_mut_pix06,
        mutation_summary="Injected +4 px/row horizontal sync skew across image rows with vertical fiducial bars.",
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("HORIZONTAL_SYNC_ERROR",),
    )

    def _mut_pix07(ds: FileDataset) -> None:
        ds.Columns = int(ds.Columns) - 8

    emit_single(
        scenario_id="PIX-07",
        tier="extended",
        category="pixel",
        filename="ext_16_pix07_dimension_mismatch.dcm",
        source_path=im1,
        mutate_fn=_mut_pix07,
        mutation_summary="Decremented Columns by 8 without resizing PixelData buffer.",
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("DIMENSION_MISMATCH",),
    )

    def _mut_pix08a(ds: FileDataset) -> None:
        ds.PhotometricInterpretation = "MONOCHROME1"
        _safe_delete(ds, 0x20500020)  # Remove PresentationLUTShape='IDENTITY' so MONOCHROME1 polarity applies
        ds.PixelData = _build_all_white_pixels(ds)

    emit_single(
        scenario_id="PIX-08a",
        tier="extended",
        category="pixel",
        filename="ext_17a_pix08_monochrome1_all_black.dcm",
        source_path=im1,
        mutate_fn=_mut_pix08a,
        mutation_summary=(
            "Set PhotometricInterpretation='MONOCHROME1' (removed conflicting PresentationLUTShape='IDENTITY') "
            "with constant 4095 pixels (inverted polarity -> displayed black -> ALL_BLACK)."
        ),
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("ALL_BLACK",),
        expected_live_notes=(
            "Under MONOCHROME1 without PresentationLUTShape='IDENTITY', max stored value 4095 renders ALL BLACK (0) "
            "in DICOM viewers and triggers error[ALL_BLACK] in Stage 4."
        ),
    )

    def _mut_pix08b(ds: FileDataset) -> None:
        ds.PhotometricInterpretation = "MONOCHROME1"
        _safe_delete(ds, 0x20500020)  # Remove PresentationLUTShape='IDENTITY' so MONOCHROME1 polarity applies
        ds.PixelData = _build_all_black_pixels(ds)

    emit_single(
        scenario_id="PIX-08b",
        tier="extended",
        category="pixel",
        filename="ext_17b_pix08_monochrome1_all_white.dcm",
        source_path=im1,
        mutate_fn=_mut_pix08b,
        mutation_summary=(
            "Set PhotometricInterpretation='MONOCHROME1' (removed conflicting PresentationLUTShape='IDENTITY') "
            "with constant 0 pixels (inverted polarity -> displayed white -> ALL_WHITE)."
        ),
        expected_stage="Stage 4 (Pixel Gate)",
        expected_codes=("ALL_WHITE",),
        expected_live_notes=(
            "Under MONOCHROME1 without PresentationLUTShape='IDENTITY', min stored value 0 renders ALL WHITE (255) "
            "in DICOM viewers and triggers error[ALL_WHITE] in Stage 4."
        ),
    )

    # Multi-slice series (PIX-09a edge air slice; PIX-09b interior dropout)
    series_templates = (im1, im2, im3, im2, im3)

    def emit_series(
        *,
        scenario_id: str,
        dir_name: str,
        series_idx: int,
        black_slice_pos: int,
        expected: tuple[str, ...],
        summary: str,
        expected_live_notes: str = "",
    ) -> None:
        series_uid = f"{_SERIES_UID_PREFIX}.{series_idx}"
        series_dir = resolved_output / dir_name
        series_dir.mkdir(parents=True, exist_ok=True)
        slice_uids: list[str] = []
        for idx, src_path in enumerate(series_templates, start=1):
            sop_uid = next_uid()
            slice_uids.append(sop_uid)
            ds = _load_clean_base(src_path, sop_uid=sop_uid)
            ds.SeriesInstanceUID = series_uid
            ds.InstanceNumber = idx
            if idx == black_slice_pos:
                ds.PixelData = _build_all_black_pixels(ds)
            _write_part10(ds, series_dir / f"slice_{idx:02d}.dcm")
        specs.append(
            FailureFixtureSpec(
                scenario_id=scenario_id,
                tier="extended",
                category="series_pixel",
                relative_path=dir_name,
                is_series_dir=True,
                source_files=_SOURCE_FILES,
                sop_instance_uids=tuple(slice_uids),
                mutation_summary=summary,
                expected_stage="Stage 4 (Series Pixel Gate)",
                expected_codes=expected,
                expected_live_notes=expected_live_notes,
            )
        )

    emit_series(
        scenario_id="PIX-09a",
        dir_name="ext_18_pix09a_series_edge_air",
        series_idx=1,
        black_slice_pos=1,
        expected=("BOUNDARY_AIR_SLICE", "ALL_BLACK"),
        summary=(
            "5-slice MR series where leading edge slice #1 is ALL_BLACK -> downgraded from BAD to SUSPECT "
            "(BOUNDARY_AIR_SLICE, retaining ALL_BLACK context)."
        ),
        expected_live_notes=(
            "Benign leading-edge air-slice scenario (contrast with PIX-09b interior slice #3): slice #1 is "
            "downgraded to GateStatus=SUSPECT (warning[BOUNDARY_AIR_SLICE] with ALL_BLACK retained in defect_codes, "
            "series_context_note, console, and log; CLI exit code 0)."
        ),
    )
    emit_series(
        scenario_id="PIX-09b",
        dir_name="ext_19_pix09b_series_interior_dropout",
        series_idx=2,
        black_slice_pos=3,
        expected=("ALL_BLACK",),
        summary="5-slice MR series where interior slice #3 is ALL_BLACK -> remains BAD (ALL_BLACK).",
        expected_live_notes=(
            "Interior slice dropout scenario (contrast with PIX-09a edge slice #1): slice #3 remains "
            "GateStatus=BAD (error[ALL_BLACK], CLI exit code 1)."
        ),
    )

    source_hashes_after = _snapshot_source_hashes(resolved_sample)
    if source_hashes_after != source_hashes_before:
        raise RuntimeError("Source files under tests/assets/sample-mr/ changed during fixture generation!")

    manifest = GenerationManifest(
        generated_at=datetime.now(UTC).isoformat(),
        source_dir=str(resolved_sample),
        output_dir=str(resolved_output),
        source_sha256=source_hashes_after,
        fixtures=tuple(specs),
    )
    manifest_path = resolved_output / "manifest.json"
    manifest_payload = {
        "generated_at": manifest.generated_at,
        "source_dir": manifest.source_dir,
        "output_dir": manifest.output_dir,
        "source_sha256": manifest.source_sha256,
        "fixtures": [asdict(spec) for spec in manifest.fixtures],
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate controlled DICOM failure fixtures from tests/assets/sample-mr/.",
    )
    parser.add_argument(
        "--sample-dir",
        type=Path,
        default=DEFAULT_SAMPLE_MR_DIR,
        help="Read-only directory containing IM_0001.dcm..IM_0003.dcm.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Destination directory for persistent defective DICOM fixtures and manifest.json.",
    )
    args = parser.parse_args(argv)
    manifest = generate_mr_failure_corpus(sample_dir=args.sample_dir, output_dir=args.output_dir)
    core_count = sum(1 for f in manifest.fixtures if f.tier == "core")
    ext_count = sum(1 for f in manifest.fixtures if f.tier == "extended")
    print(f"Generated {len(manifest.fixtures)} failure fixtures ({core_count} core, {ext_count} extended).")
    print(f"Output directory (retained on disk): {manifest.output_dir}")
    print(f"Manifest: {Path(manifest.output_dir) / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
