"""Offline unit tests for the gosmart-dck CLI, status classification, and per-instance CSV export."""

import csv
import io
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pydicom
import pytest
from models.dictionary import (
    CiodSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian
from rich.console import Console
from typer.testing import CliRunner

from gosmart_dck import __version__
from gosmart_dck.cli.commands import app, execute_cli_validation
from gosmart_dck.core.config import Settings
from gosmart_dck.model.pixel import DecodeStatus, DefectCode, FrameAssessment, GateStatus
from gosmart_dck.model.validation import (
    ComplianceStatus,
    ConditionEval,
    ElementAssessment,
    FileValidationResult,
    InstanceStatus,
    IodAssessment,
    Part10Assessment,
    Part10Finding,
    RequirementType,
)
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.dictionary_service import MockDictionaryClient
from gosmart_dck.service.report_service import (
    ELEMENT_CSV_COLUMNS,
    IOD_CSV_COLUMNS,
    PIXEL_CSV_COLUMNS,
    CsvReportWriterService,
    classify_file_status,
    sanitize_filename_stem,
)

CT_SOP_CLASS_UID = "1.2.840.10008.5.1.4.1.1.2"


def _make_mock_ct_client(*, include_conditional_elem: bool = False) -> MockDictionaryClient:
    """Create a complete offline MockDictionaryClient where synthetic CT slices pass cleanly."""
    ciod = CiodSpecification(
        sop_class_uid=CT_SOP_CLASS_UID,
        ciod_id="ct-image",
        ciod_name="CT Image",
        modules=(
            ModuleUsageSpec(
                module_id="patient",
                module_name="Patient",
                information_entity="Patient",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="sop-common",
                module_name="SOP Common",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="image-pixel",
                module_name="Image Pixel",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
        ),
    )

    sop_elements: list[ElementRequirementSpec] = [
        ElementRequirementSpec(path="00080016", tag="00080016", requirement_type="1"),
        ElementRequirementSpec(path="00080018", tag="00080018", requirement_type="1"),
        ElementRequirementSpec(path="00080060", tag="00080060", requirement_type="1"),
        ElementRequirementSpec(path="0020000D", tag="0020000D", requirement_type="1"),
        ElementRequirementSpec(path="0020000E", tag="0020000E", requirement_type="1"),
        ElementRequirementSpec(path="00200013", tag="00200013", requirement_type="2"),
    ]
    if include_conditional_elem:
        sop_elements.append(
            ElementRequirementSpec(
                path="00080008",
                tag="00080008",
                requirement_type="1C",
                conditional_statement="Required if image is derived.",
            )
        )

    return MockDictionaryClient(
        dictionary_version="2026a-cli-test",
        ciods={CT_SOP_CLASS_UID: ciod},
        container_elements={
            "patient": (
                ElementRequirementSpec(path="00100010", tag="00100010", requirement_type="2"),
                ElementRequirementSpec(path="00100020", tag="00100020", requirement_type="2"),
            ),
            "sop-common": tuple(sop_elements),
            "image-pixel": (
                ElementRequirementSpec(path="00280002", tag="00280002", requirement_type="1"),
                ElementRequirementSpec(path="00280004", tag="00280004", requirement_type="1"),
                ElementRequirementSpec(path="00280010", tag="00280010", requirement_type="1"),
                ElementRequirementSpec(path="00280011", tag="00280011", requirement_type="1"),
                ElementRequirementSpec(path="00280100", tag="00280100", requirement_type="1"),
                ElementRequirementSpec(path="00280101", tag="00280101", requirement_type="1"),
                ElementRequirementSpec(path="00280102", tag="00280102", requirement_type="1"),
                ElementRequirementSpec(path="00280103", tag="00280103", requirement_type="1"),
                ElementRequirementSpec(path="7FE00010", tag="7FE00010", requirement_type="1"),
            ),
        },
        elements={
            "00080008": ElementDictionaryEntry(tag="00080008", keyword="ImageType", allowed_vrs=("CS",), vm_spec="2-n"),
            "00080016": ElementDictionaryEntry(tag="00080016", keyword="SOPClassUID", allowed_vrs=("UI",), vm_spec="1"),
            "00080018": ElementDictionaryEntry(
                tag="00080018", keyword="SOPInstanceUID", allowed_vrs=("UI",), vm_spec="1"
            ),
            "00080060": ElementDictionaryEntry(tag="00080060", keyword="Modality", allowed_vrs=("CS",), vm_spec="1"),
            "00100010": ElementDictionaryEntry(
                tag="00100010",
                keyword="PatientName",
                allowed_vrs=("PN",),
                vm_spec="1",
                ps315_confidentiality_basic=True,
            ),
            "00100020": ElementDictionaryEntry(
                tag="00100020",
                keyword="PatientID",
                allowed_vrs=("LO",),
                vm_spec="1",
                ps315_confidentiality_basic=True,
            ),
            "0020000D": ElementDictionaryEntry(
                tag="0020000D", keyword="StudyInstanceUID", allowed_vrs=("UI",), vm_spec="1"
            ),
            "0020000E": ElementDictionaryEntry(
                tag="0020000E", keyword="SeriesInstanceUID", allowed_vrs=("UI",), vm_spec="1"
            ),
            "00200013": ElementDictionaryEntry(
                tag="00200013", keyword="InstanceNumber", allowed_vrs=("IS",), vm_spec="1"
            ),
            "00280002": ElementDictionaryEntry(
                tag="00280002", keyword="SamplesPerPixel", allowed_vrs=("US",), vm_spec="1"
            ),
            "00280004": ElementDictionaryEntry(
                tag="00280004", keyword="PhotometricInterpretation", allowed_vrs=("CS",), vm_spec="1"
            ),
            "00280010": ElementDictionaryEntry(tag="00280010", keyword="Rows", allowed_vrs=("US",), vm_spec="1"),
            "00280011": ElementDictionaryEntry(tag="00280011", keyword="Columns", allowed_vrs=("US",), vm_spec="1"),
            "00280100": ElementDictionaryEntry(
                tag="00280100", keyword="BitsAllocated", allowed_vrs=("US",), vm_spec="1"
            ),
            "00280101": ElementDictionaryEntry(tag="00280101", keyword="BitsStored", allowed_vrs=("US",), vm_spec="1"),
            "00280102": ElementDictionaryEntry(tag="00280102", keyword="HighBit", allowed_vrs=("US",), vm_spec="1"),
            "00280103": ElementDictionaryEntry(
                tag="00280103", keyword="PixelRepresentation", allowed_vrs=("US",), vm_spec="1"
            ),
            "7FE00010": ElementDictionaryEntry(
                tag="7FE00010", keyword="PixelData", allowed_vrs=("OB", "OW"), vm_spec="1"
            ),
        },
    )


def _write_synthetic_ct(
    path: Path,
    *,
    sop_instance_uid: str,
    series_uid: str = "1.2.840.113619.2.55.3.100",
    instance_number: int = 1,
    headerless: bool = False,
    patient_name: str = "Synthetic^PatientZero",
    patient_id: str = "SYNTH-PHI-9999",
    all_black: bool = False,
) -> Path:
    if headerless:
        ds: pydicom.Dataset = pydicom.Dataset()
    else:
        meta = FileMetaDataset()
        meta.FileMetaInformationVersion = b"\x00\x01"
        meta.MediaStorageSOPClassUID = CT_SOP_CLASS_UID
        meta.MediaStorageSOPInstanceUID = sop_instance_uid
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        meta.ImplementationClassUID = "1.2.826.0.1.3680043.8.498.1"
        ds = FileDataset(io.BytesIO(), {}, file_meta=meta, preamble=b"\x00" * 128)

    ds.SOPClassUID = CT_SOP_CLASS_UID
    ds.SOPInstanceUID = sop_instance_uid
    ds.SeriesInstanceUID = series_uid
    ds.StudyInstanceUID = "1.2.840.113619.2.55.1.100"
    ds.Modality = "CT"
    ds.PatientName = patient_name
    ds.PatientID = patient_id
    ds.InstanceNumber = str(instance_number)
    ds.Rows = 64
    ds.Columns = 64
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1

    if all_black:
        arr = np.full((64, 64), -32768, dtype=np.int16)
    else:
        yy, xx = np.mgrid[0:64, 0:64]
        arr = ((yy * 12 + xx * 9) - 500).astype(np.int16)

    ds.PixelData = arr.tobytes()

    path.parent.mkdir(parents=True, exist_ok=True)
    if headerless:
        pydicom.dcmwrite(
            path,
            ds,
            implicit_vr=True,
            little_endian=True,
            enforce_file_format=False,
        )
    else:
        pydicom.dcmwrite(path, ds, enforce_file_format=True)
    return path


def _make_base_result(
    *,
    part10: Part10Assessment | None = None,
    iod_assessments: tuple[IodAssessment, ...] = (),
    element_assessments: tuple[ElementAssessment, ...] = (),
    frame_assessments: tuple[FrameAssessment, ...] = (),
    warnings: tuple[str, ...] = (),
) -> FileValidationResult:
    return FileValidationResult(
        run_id="run-status-test",
        created_at=datetime.now(UTC),
        file_name="sample.dcm",
        sop_instance_uid="1.2.840.10008.99.1",
        part10=part10 or Part10Assessment(valid=True, has_preamble=True, has_dicm_magic=True),
        iod_assessments=iod_assessments,
        element_assessments=element_assessments,
        frame_assessments=frame_assessments,
        warnings=warnings,
    )


def test_classify_file_status_rules() -> None:
    # Clean passing file -> ok
    assert classify_file_status(_make_base_result()) == InstanceStatus.OK

    # CONDITIONAL_UNVERIFIED alone remains informational -> ok
    cond_only = _make_base_result(
        element_assessments=(
            ElementAssessment(
                run_id="r",
                instance_uid="1.2.3",
                attribute_path="00080008",
                tag="(0008,0008)",
                requirement_type=RequirementType.TYPE_1C,
                condition_eval=ConditionEval.CONDITIONAL_UNVERIFIED,
                compliance_status=ComplianceStatus.CONDITIONAL_UNVERIFIED,
            ),
        ),
        iod_assessments=(
            IodAssessment(
                run_id="r",
                instance_uid="1.2.3",
                container_name="Overlay Plane",
                usage="C",
                condition_eval=ConditionEval.CONDITIONAL_UNVERIFIED,
                compliance_status=ComplianceStatus.CONDITIONAL_UNVERIFIED,
            ),
        ),
    )
    assert classify_file_status(cond_only) == InstanceStatus.OK

    # Headerless Part-10 warning (valid=False but only WARN finding) -> warn
    headerless_warn = _make_base_result(
        part10=Part10Assessment(
            valid=False,
            has_preamble=False,
            has_dicm_magic=False,
            findings=(
                Part10Finding(
                    code="MISSING_PART10_PREAMBLE",
                    severity=ComplianceStatus.WARN,
                    detail="Missing preamble",
                ),
            ),
        )
    )
    assert classify_file_status(headerless_warn) == InstanceStatus.WARN

    # Frame SUSPECT -> warn
    suspect_frame = _make_base_result(
        frame_assessments=(FrameAssessment(instance_uid="1.2.3", gate_status=GateStatus.SUSPECT),)
    )
    assert classify_file_status(suspect_frame) == InstanceStatus.WARN

    # Element WARN -> warn
    elem_warn = _make_base_result(
        element_assessments=(
            ElementAssessment(
                run_id="r",
                instance_uid="1.2.3",
                attribute_path="00080060",
                tag="(0008,0060)",
                compliance_status=ComplianceStatus.WARN,
            ),
        )
    )
    assert classify_file_status(elem_warn) == InstanceStatus.WARN

    # Frame BAD or DECODE_FAILURE -> error
    bad_frame = _make_base_result(
        frame_assessments=(
            FrameAssessment(
                instance_uid="1.2.3",
                decode_status=DecodeStatus.ERROR,
                gate_status=GateStatus.BAD,
                defect_codes=(DefectCode.DECODE_FAILURE,),
            ),
        )
    )
    assert classify_file_status(bad_frame) == InstanceStatus.ERROR

    # Part-10 FAIL -> error
    part10_fail = _make_base_result(
        part10=Part10Assessment(
            valid=False,
            findings=(
                Part10Finding(
                    code="DICOM_PARSE_FAILURE",
                    severity=ComplianceStatus.FAIL,
                    detail="Not a DICOM file",
                ),
            ),
        )
    )
    assert classify_file_status(part10_fail) == InstanceStatus.ERROR


def test_sanitize_filename_stem_and_collision_disambiguation(tmp_path: Path) -> None:
    assert sanitize_filename_stem("1.2.840.10008.1.2") == "1.2.840.10008.1.2"
    assert sanitize_filename_stem("../../etc/passwd") == "etc_passwd"
    assert sanitize_filename_stem("   ...  ", fallback="unknown") == "unknown"

    writer = CsvReportWriterService(settings=Settings(_env_file=None))  # type: ignore[call-arg]
    res = _make_base_result()
    used: set[str] = set()

    first = writer.write_instance_reports(res, output_dir=tmp_path, used_stems=used)
    second = writer.write_instance_reports(res, output_dir=tmp_path, used_stems=used)

    assert first.file_stem == "1.2.840.10008.99.1"
    assert second.file_stem == "1.2.840.10008.99.1__2"
    assert first.iod_csv_path.name == "1.2.840.10008.99.1.ok.iod.csv"
    assert second.iod_csv_path.name == "1.2.840.10008.99.1__2.ok.iod.csv"
    assert first.element_csv_path.is_file()
    assert second.pixel_csv_path.is_file()


def test_cli_minimum_single_file_writes_to_cwd_and_zero_phi_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_dir = tmp_path / "inputs"
    cwd_dir = tmp_path / "work"
    cwd_dir.mkdir()
    sop_uid = "1.2.840.113619.2.55.3.100.1"
    dcm_path = _write_synthetic_ct(
        input_dir / "ct_single.dcm",
        sop_instance_uid=sop_uid,
        patient_name="Secret^ClinicalName",
        patient_id="PHI-ID-424242",
    )

    monkeypatch.chdir(cwd_dir)
    cfg = Settings(_env_file=None, REDACT_PHI=True)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(include_conditional_elem=True), settings=cfg)
    writer = CsvReportWriterService(settings=cfg)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = execute_cli_validation(
        input_file=dcm_path,
        settings=cfg,
        validator=validator,
        report_writer=writer,
        console=Console(file=out_buf, force_terminal=False, width=160),
        err_console=Console(file=err_buf, force_terminal=False, width=160),
    )

    assert exit_code == 0
    assert err_buf.getvalue() == ""

    iod_file = cwd_dir / f"{sop_uid}.ok.iod.csv"
    elem_file = cwd_dir / f"{sop_uid}.ok.element.csv"
    pix_file = cwd_dir / f"{sop_uid}.ok.pixel.csv"
    assert iod_file.is_file()
    assert elem_file.is_file()
    assert pix_file.is_file()

    # Verify RFC 4180 CSV headers preserved
    with iod_file.open("r", encoding="utf-8", newline="") as f:
        assert tuple(next(csv.reader(f))) == IOD_CSV_COLUMNS
    with elem_file.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
        assert tuple(rows[0]) == ELEMENT_CSV_COLUMNS
        assert "Secret^ClinicalName" not in elem_file.read_text(encoding="utf-8")
        assert "PHI-ID-424242" not in elem_file.read_text(encoding="utf-8")
    with pix_file.open("r", encoding="utf-8", newline="") as f:
        assert tuple(next(csv.reader(f))) == PIXEL_CSV_COLUMNS

    # Verify zero-PHI console output and summary details
    console_out = out_buf.getvalue()
    assert "Secret^ClinicalName" not in console_out
    assert "PHI-ID-424242" not in console_out
    assert "ct_single.dcm" in console_out
    assert "OK" in console_out
    assert "NOT INTENDED FOR CLINICAL PRODUCTION USE" in console_out


def test_cli_input_folder_skips_hidden_handles_non_dicom_and_writes_to_output_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    monkeypatch.chdir(cwd_dir)

    in_dir = tmp_path / "dicom_batch"
    out_dir = tmp_path / "csv_out"

    uid_ok = "1.2.840.113619.2.55.3.200.1"
    uid_warn = "1.2.840.113619.2.55.3.200.2"
    uid_hidden_file = "1.2.840.113619.2.55.3.200.98"
    uid_hidden_dir = "1.2.840.113619.2.55.3.200.99"

    # Valid DICOM file without .dcm extension
    _write_synthetic_ct(in_dir / "IM_0001", sop_instance_uid=uid_ok, instance_number=1)
    # Headerless DICOM in nested non-hidden subdirectory -> warn
    _write_synthetic_ct(
        in_dir / "nested" / "headerless.dcm",
        sop_instance_uid=uid_warn,
        instance_number=2,
        headerless=True,
    )
    # Non-DICOM regular file (must be processed without extension pre-check -> error)
    (in_dir / "not_a_dicom.txt").write_text("plain text payload", encoding="utf-8")
    # Hidden file at root (must be skipped)
    _write_synthetic_ct(in_dir / ".hidden_slice.dcm", sop_instance_uid=uid_hidden_file, instance_number=3)
    (in_dir / ".DS_Store").write_bytes(b"\x00\x01\x02")
    # File inside hidden subdirectory (must be skipped)
    _write_synthetic_ct(in_dir / ".git" / "inside_hidden.dcm", sop_instance_uid=uid_hidden_dir, instance_number=4)

    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg)
    writer = CsvReportWriterService(settings=cfg)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = execute_cli_validation(
        input_folder=in_dir,
        output_folder=out_dir,
        recursive=True,
        settings=cfg,
        validator=validator,
        report_writer=writer,
        console=Console(file=out_buf, force_terminal=False, width=160),
        err_console=Console(file=err_buf, force_terminal=False, width=160),
    )

    # One file is non-DICOM (error) -> exit code 1
    assert exit_code == 1
    # CWD remains untouched because -o was specified
    assert list(cwd_dir.iterdir()) == []

    created_names = sorted(p.name for p in out_dir.iterdir())
    assert created_names == sorted(
        [
            f"{uid_ok}.ok.iod.csv",
            f"{uid_ok}.ok.element.csv",
            f"{uid_ok}.ok.pixel.csv",
            f"{uid_warn}.warn.iod.csv",
            f"{uid_warn}.warn.element.csv",
            f"{uid_warn}.warn.pixel.csv",
            "gosmart_dck_diagnostics.log",
            "not_a_dicom.error.iod.csv",
            "not_a_dicom.error.element.csv",
            "not_a_dicom.error.pixel.csv",
        ]
    )
    # Hidden files and hidden directory contents must not appear in output or console
    console_out = out_buf.getvalue()
    assert ".DS_Store" not in console_out
    assert ".hidden_slice.dcm" not in console_out
    assert "inside_hidden.dcm" not in console_out
    assert "DICOM_PARSE_FAILURE" in console_out
    assert (out_dir / "gosmart_dck_diagnostics.log").is_file()


def test_cli_non_recursive_folder_scan(tmp_path: Path) -> None:
    in_dir = tmp_path / "batch"
    out_dir = tmp_path / "out"
    uid_top = "1.2.840.113619.2.55.3.300.1"
    uid_sub = "1.2.840.113619.2.55.3.300.2"

    _write_synthetic_ct(in_dir / "top.dcm", sop_instance_uid=uid_top)
    _write_synthetic_ct(in_dir / "sub" / "nested.dcm", sop_instance_uid=uid_sub)

    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg)
    writer = CsvReportWriterService(settings=cfg)

    exit_code = execute_cli_validation(
        input_folder=in_dir,
        output_folder=out_dir,
        recursive=False,
        settings=cfg,
        validator=validator,
        report_writer=writer,
        console=Console(file=io.StringIO(), force_terminal=False),
        err_console=Console(file=io.StringIO(), force_terminal=False),
    )

    assert exit_code == 0
    created_names = sorted(p.name for p in out_dir.iterdir())
    assert created_names == sorted(
        [
            f"{uid_top}.ok.iod.csv",
            f"{uid_top}.ok.element.csv",
            f"{uid_top}.ok.pixel.csv",
            "gosmart_dck_diagnostics.log",
        ]
    )


def test_cli_empty_folder_exits_zero_without_writing_csvs(tmp_path: Path) -> None:
    in_dir = tmp_path / "empty_in"
    in_dir.mkdir()
    (in_dir / ".hidden_only").write_text("hidden", encoding="utf-8")
    out_dir = tmp_path / "out"

    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg)
    writer = CsvReportWriterService(settings=cfg)

    out_buf = io.StringIO()
    exit_code = execute_cli_validation(
        input_folder=in_dir,
        output_folder=out_dir,
        settings=cfg,
        validator=validator,
        report_writer=writer,
        console=Console(file=out_buf, force_terminal=False),
        err_console=Console(file=io.StringIO(), force_terminal=False),
    )

    assert exit_code == 0
    assert "No eligible non-hidden files" in out_buf.getvalue()
    assert not out_dir.exists()


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def test_cli_argument_validation_and_help_flags(tmp_path: Path) -> None:
    runner = CliRunner()

    # --help shows --input-folder and --output-folder (no camelCase options)
    help_res = runner.invoke(app, ["--help"], env={"COLUMNS": "160"})
    assert help_res.exit_code == 0
    plain_help = _strip_ansi(help_res.output)
    assert "--input-folder" in plain_help
    assert "--output-folder" in plain_help
    assert "--diagnostic-log" in plain_help
    assert "--patient-name-policy" in plain_help
    assert "--inputFolder" not in plain_help
    assert "--outputFolder" not in plain_help

    # --version prints package version
    ver_res = runner.invoke(app, ["--version"])
    assert ver_res.exit_code == 0
    assert f"gosmart-dck {__version__}" in _strip_ansi(ver_res.output)

    # No arguments -> exit code 2
    no_args = runner.invoke(app, [])
    assert no_args.exit_code == 2

    # Both positional file and -i -> exit code 2
    sample_file = tmp_path / "a.dcm"
    sample_file.write_bytes(b"x")
    both_res = runner.invoke(app, [str(sample_file), "-i", str(tmp_path)])
    assert both_res.exit_code == 2

    # Directory passed positionally -> exit code 2
    dir_pos = runner.invoke(app, [str(tmp_path)])
    assert dir_pos.exit_code == 2

    # Nonexistent file -> exit code 2
    missing_file = runner.invoke(app, [str(tmp_path / "missing.dcm")])
    assert missing_file.exit_code == 2

    # File passed to -i -> exit code 2
    file_as_folder = runner.invoke(app, ["-i", str(sample_file)])
    assert file_as_folder.exit_code == 2


def test_python_module_entrypoint_help() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gosmart_dck", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    plain_stdout = _strip_ansi(proc.stdout)
    assert "--input-folder" in plain_stdout
    assert "--output-folder" in plain_stdout


def test_typer_cli_runner_end_to_end_single_and_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    sop_uid = "1.2.840.113619.2.55.3.400.1"
    dcm_path = _write_synthetic_ct(in_dir / "slice.dcm", sop_instance_uid=sop_uid, all_black=True)

    mock_client = _make_mock_ct_client()
    real_cls = ComplianceValidator

    def _mock_validator_factory(*, settings: Settings | None = None) -> ComplianceValidator:
        return real_cls(dictionary_client=mock_client, settings=settings)

    monkeypatch.setattr("gosmart_dck.cli.commands.ComplianceValidator", _mock_validator_factory)
    runner = CliRunner()

    # Single file with --no-evaluate-pixels -> skips ALL_BLACK pixel gate -> ok (exit 0)
    res_ok = runner.invoke(app, [str(dcm_path), "-o", str(out_dir), "--no-evaluate-pixels"])
    assert res_ok.exit_code == 0
    assert (out_dir / f"{sop_uid}.ok.iod.csv").is_file()
    assert (out_dir / f"{sop_uid}.ok.element.csv").is_file()
    assert (out_dir / f"{sop_uid}.ok.pixel.csv").is_file()
    assert (out_dir / "gosmart_dck_diagnostics.log").is_file()

    # Folder mode with pixel evaluation enabled -> ALL_BLACK triggers BAD -> error (exit 1)
    out_dir_err = tmp_path / "out_err"
    res_err = runner.invoke(
        app,
        ["--input-folder", str(in_dir), "--output-folder", str(out_dir_err), "-v"],
    )
    assert res_err.exit_code == 1
    assert (out_dir_err / f"{sop_uid}.error.pixel.csv").is_file()
    assert "ALL_BLACK" in res_err.output
    assert "= help:" in res_err.output


def test_cli_dictionary_outage_fails_fast_with_compiler_diagnostic(tmp_path: Path) -> None:
    from gosmart_dck.core.exceptions import DictionaryServiceError

    class _DownDict:
        def get_health(self) -> Any:
            raise DictionaryServiceError("connection refused")

        def get_ciod_specification(self, sop_class_uid: str) -> Any:
            raise DictionaryServiceError("connection refused")

        def get_container_elements(self, container_id: str) -> Any:
            raise DictionaryServiceError("connection refused")

        def get_element_dictionary_entry(self, tag: str) -> Any:
            raise DictionaryServiceError("connection refused")

        def get_context_group(self, cid: str) -> Any:
            raise DictionaryServiceError("connection refused")

    dcm_path = _write_synthetic_ct(tmp_path / "in" / "slice.dcm", sop_instance_uid="1.2.3.401")
    out_dir = tmp_path / "out"
    cfg = Settings(_env_file=None, DICTIONARY_BASE_URL="http://localhost:9999")  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_DownDict(), settings=cfg)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    code = execute_cli_validation(
        input_file=dcm_path,
        output_folder=out_dir,
        settings=cfg,
        validator=validator,
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_buf, force_terminal=False, width=160),
        err_console=Console(file=err_buf, force_terminal=False, width=160),
    )

    assert code == 1
    err_text = err_buf.getvalue()
    assert "error[DICTIONARY_SERVICE_UNAVAILABLE]" in err_text
    assert "= help:" in err_text
    assert "http://localhost:9999" in err_text
    assert not (out_dir / "gosmart_dck_diagnostics.log").exists()


def test_cli_compiler_diagnostics_console_log_and_pn_policies(tmp_path: Path) -> None:
    from gosmart_dck.core.config import PatientNamePolicy

    dcm_path = _write_synthetic_ct(tmp_path / "pn_case.dcm", sop_instance_uid="1.2.3.402")
    ds = pydicom.dcmread(dcm_path)
    ds.PatientName = "SECRET_PHI_NAME"
    ds.save_as(dcm_path)

    # 1. standard policy -> ok + info[PN_EXTENDED_CHECK_SKIPPED] in console & custom log
    out_std = tmp_path / "out_std"
    custom_log = tmp_path / "custom" / "diag.log"
    cfg_std = Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD)  # type: ignore[call-arg]
    out_buf = io.StringIO()
    code_std = execute_cli_validation(
        input_file=dcm_path,
        output_folder=out_std,
        diagnostic_log=custom_log,
        redact_phi=False,
        settings=cfg_std,
        validator=ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg_std),
        report_writer=CsvReportWriterService(settings=cfg_std),
        console=Console(file=out_buf, force_terminal=False, width=160),
        err_console=Console(file=io.StringIO(), force_terminal=False, width=160),
    )
    assert code_std == 0
    console_std = out_buf.getvalue()
    log_std = custom_log.read_text(encoding="utf-8")
    for text in (console_std, log_std):
        assert "info[PN_EXTENDED_CHECK_SKIPPED]" in text
        assert "= help:" in text
        assert "SECRET_PHI_NAME" not in text

    # 2. strict policy -> exit 1 + error[PN_MISSING_FULL_NAME] in console & default log
    out_strict = tmp_path / "out_strict"
    cfg_strict = Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STRICT)  # type: ignore[call-arg]
    out_buf_strict = io.StringIO()
    code_strict = execute_cli_validation(
        input_file=dcm_path,
        output_folder=out_strict,
        redact_phi=False,
        settings=cfg_strict,
        validator=ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg_strict),
        report_writer=CsvReportWriterService(settings=cfg_strict),
        console=Console(file=out_buf_strict, force_terminal=False, width=160),
        err_console=Console(file=io.StringIO(), force_terminal=False, width=160),
    )
    assert code_strict == 1
    default_log = out_strict / "gosmart_dck_diagnostics.log"
    assert default_log.is_file()
    log_strict = default_log.read_text(encoding="utf-8")
    console_strict = out_buf_strict.getvalue()
    for text in (console_strict, log_strict):
        assert "error[PN_MISSING_FULL_NAME]" in text
        assert "= help:" in text
        assert "PN_EXTENDED_CHECK_SKIPPED" not in text
        assert "SECRET_PHI_NAME" not in text


def test_cli_unmapped_element_diagnostics_show_module_retirement_and_keep_phi_redacted(tmp_path: Path) -> None:
    from models.dictionary import ConditionExpr, ConditionOperator, DefiningModuleRef
    from pydicom.dataelem import DataElement

    sop_uid = "1.2.840.113619.2.55.3.500.1"
    dcm_path = _write_synthetic_ct(tmp_path / "unmapped_cases.dcm", sop_instance_uid=sop_uid)
    ds = pydicom.dcmread(dcm_path)
    # 1. PHI-redacted out-of-IOD attribute in active module
    ds.add(DataElement(0x00400003, "TM", "143025"))
    # 2. Active attribute in retired defining module
    ds.add(DataElement(0x00400001, "AE", "OLD_WORKLIST_AE"))
    # 3. Retired PS3.6 attribute without defining module
    ds.add(DataElement(0x00101000, "LO", "PHI_OTHER_ID_888"))
    # 4. Active attribute without defining_modules metadata from Dictionary Service
    ds.add(DataElement(0x00400004, "DA", "20260401"))
    # 5. Inactive conditional module attribute (Modality == CT, condition requires MR)
    ds.add(DataElement(0x00180080, "DS", "500"))
    ds.save_as(dcm_path)

    base_client = _make_mock_ct_client()
    base_ciod = base_client.get_ciod_specification(CT_SOP_CLASS_UID)
    assert base_ciod is not None

    extended_ciod = CiodSpecification(
        sop_class_uid=base_ciod.sop_class_uid,
        ciod_id=base_ciod.ciod_id,
        ciod_name=base_ciod.ciod_name,
        modules=(
            *base_ciod.modules,
            ModuleUsageSpec(
                module_id="mr-only-cond",
                module_name="MR Image",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.TAG_EQUALS,
                    tag="00080060",
                    value="MR",
                ),
            ),
        ),
    )

    container_elements = {
        "patient": base_client.get_container_elements("patient"),
        "sop-common": base_client.get_container_elements("sop-common"),
        "image-pixel": base_client.get_container_elements("image-pixel"),
        "mr-only-cond": (ElementRequirementSpec(path="mr-only-cond:00180080", tag="00180080", requirement_type="1"),),
    }

    elements = dict(base_client._elements)
    elements.update(
        {
            "00400003": ElementDictionaryEntry(
                tag="00400003",
                keyword="ScheduledProcedureStepStartTime",
                allowed_vrs=("TM",),
                vm_spec="1",
                is_retired=False,
                ps315_confidentiality_basic=True,
                defining_modules=(
                    DefiningModuleRef(
                        module_id="scheduled-procedure-step",
                        module_name="Scheduled Procedure Step",
                        is_retired=False,
                    ),
                ),
            ),
            "00400001": ElementDictionaryEntry(
                tag="00400001",
                keyword="ScheduledStationAETitle",
                allowed_vrs=("AE",),
                vm_spec="1-n",
                is_retired=False,
                defining_modules=(
                    DefiningModuleRef(
                        module_id="retired-worklist",
                        module_name="Retired Worklist",
                        is_retired=True,
                    ),
                ),
            ),
            "00101000": ElementDictionaryEntry(
                tag="00101000",
                keyword="OtherPatientIDs",
                allowed_vrs=("LO",),
                vm_spec="1-n",
                is_retired=True,
                ps315_confidentiality_basic=True,
                defining_modules=(),
            ),
            "00400004": ElementDictionaryEntry(
                tag="00400004",
                keyword="ScheduledProcedureStepEndDate",
                allowed_vrs=("DA",),
                vm_spec="1",
                is_retired=False,
                ps315_confidentiality_basic=True,
                defining_modules=(),
            ),
            "00180080": ElementDictionaryEntry(
                tag="00180080",
                keyword="RepetitionTime",
                allowed_vrs=("DS",),
                vm_spec="1",
                is_retired=False,
                defining_modules=(
                    DefiningModuleRef(module_id="mr-only-cond", module_name="MR Image", is_retired=False),
                ),
            ),
        }
    )

    client = MockDictionaryClient(
        dictionary_version="2026a-unmapped-cli",
        ciods={CT_SOP_CLASS_UID: extended_ciod},
        container_elements=container_elements,
        elements=elements,
    )

    out_dir = tmp_path / "out"
    cfg = Settings(_env_file=None, REDACT_PHI=True)  # type: ignore[call-arg]
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = execute_cli_validation(
        input_file=dcm_path,
        output_folder=out_dir,
        verbose=True,
        settings=cfg,
        validator=ComplianceValidator(dictionary_client=client, settings=cfg),
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_buf, force_terminal=False, width=300),
        err_console=Console(file=err_buf, force_terminal=False, width=300),
    )

    assert exit_code == 0
    assert err_buf.getvalue() == ""

    console_text = out_buf.getvalue()
    log_text = (out_dir / "gosmart_dck_diagnostics.log").read_text(encoding="utf-8")

    for text in (console_text, log_text):
        # PHI values must remain strictly redacted
        assert "143025" not in text
        assert "PHI_OTHER_ID_888" not in text
        assert "20260401" not in text
        assert "value=[REDACTED]" in text

        # 1. Active out-of-IOD module
        assert "Scheduled Procedure Step (out-of-IOD)" in text
        assert (
            "reason: Active PS3.6 attribute (attribute retired=no) belongs to module 'Scheduled Procedure Step' "
            "(module retired=no), which is not a module of CIOD 'CT Image' (1.2.840.10008.5.1.4.1.1.2)."
        ) in text
        assert "Remove this out-of-IOD attribute from module 'Scheduled Procedure Step'" in text

        # 2. Retired module
        assert "Retired Worklist (retired)" in text
        assert "belongs to retired DICOM module 'Retired Worklist' (module retired=yes)" in text
        assert "Remove attributes from retired module 'Retired Worklist'" in text

        # 3. Retired attribute
        assert "Unmapped (retired; not in CT Image)" in text
        assert "Attribute is retired in DICOM PS3.6 (attribute retired=yes)" in text
        assert "Remove this retired DICOM PS3.6 attribute" in text

        # 4. Unknown defining module fallback
        assert "defining module & module retirement status not provided by Dictionary Service" in text
        assert "(the attribute is not retired in PS3.6)" in text

        # 5. Inactive conditional module
        assert "MR Image (inactive: NOT_MET)" in text
        assert "Conditional (C) module 'MR Image' (module retired=no; attribute retired=no)" in text
        assert "evaluated NOT_MET" in text

    # Verify element.csv preserves exact 20-column schema and enriched module_or_macro / finding_detail
    elem_csv_path = out_dir / f"{sop_uid}.warn.element.csv"
    assert elem_csv_path.is_file()
    with elem_csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert tuple(rows[0]) == ELEMENT_CSV_COLUMNS
    header_idx = {name: i for i, name in enumerate(rows[0])}
    by_path = {row[header_idx["attribute_path"]]: row for row in rows[1:]}
    assert by_path["00400003"][header_idx["module_or_macro"]] == "Scheduled Procedure Step (out-of-IOD)"
    assert by_path["00400003"][header_idx["display_value"]] == "[REDACTED]"
    assert "Scheduled Procedure Step" in by_path["00400003"][header_idx["finding_detail"]]
    assert "143025" not in by_path["00400003"][header_idx["finding_detail"]]


def test_cli_patient_name_policy_flag_csv_visibility_and_non_verbose_info_notice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydicom.dataelem import DataElement

    sop_uid = "1.2.840.113619.2.55.3.600.1"
    dcm_path = _write_synthetic_ct(
        tmp_path / "pn_many_warns.dcm",
        sop_instance_uid=sop_uid,
        patient_name="Yamada^Taro",
    )
    # Add UTF-8 charset + Ideographic-only PatientName and >12 out-of-IOD tags so non-verbose hits 12-item truncation
    ds = pydicom.dcmread(dcm_path)
    ds.SpecificCharacterSet = "ISO_IR 192"
    ds.PatientName = "Yamada^Taro=山田^太郎"
    extra_tags = [
        (0x00080021, "DA", "20260101"),
        (0x00080022, "DA", "20260101"),
        (0x00080023, "DA", "20260101"),
        (0x00080031, "TM", "120000"),
        (0x00080032, "TM", "120000"),
        (0x00080033, "TM", "120000"),
        (0x00080070, "LO", "GoSmart"),
        (0x00080080, "LO", "TestClinic"),
        (0x00081030, "LO", "StudyDesc"),
        (0x0008103E, "LO", "SeriesDesc"),
        (0x00081090, "LO", "ModelX"),
        (0x00180015, "CS", "ABDOMEN"),
        (0x00180050, "DS", "5.0"),
        (0x00181020, "LO", "SW1"),
    ]
    for tag_int, vr, val in extra_tags:
        ds.add(DataElement(tag_int, vr, val))
    ds.save_as(dcm_path)

    mock_client = _make_mock_ct_client()
    real_cls = ComplianceValidator

    def _mock_validator_factory(*, settings: Settings | None = None) -> ComplianceValidator:
        return real_cls(dictionary_client=mock_client, settings=settings)

    monkeypatch.setattr("gosmart_dck.cli.commands.ComplianceValidator", _mock_validator_factory)
    runner = CliRunner()

    # 1. Even with env set to 'standard', CLI '--patient-name-policy strict' enforces full PN checks
    monkeypatch.setenv("GOSMART_DCK_PATIENT_NAME_POLICY", "standard")
    out_strict = tmp_path / "out_strict"
    res_strict = runner.invoke(app, [str(dcm_path), "-o", str(out_strict), "--patient-name-policy", "strict"])
    assert res_strict.exit_code == 1
    strict_csv = out_strict / f"{sop_uid}.error.element.csv"
    assert strict_csv.is_file()
    with strict_csv.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    idx = {name: i for i, name in enumerate(rows[0])}
    pn_strict = next(r for r in rows[1:] if r[idx["attribute_path"]] == "00100010")
    assert pn_strict[idx["compliance_status"]] == "FAIL"
    assert "PN_MISSING_PHONETIC_GROUP" in pn_strict[idx["error_codes"]]
    assert "Yamada" not in pn_strict[idx["finding_detail"]]

    # 2. Even with env set to 'strict', CLI '--patient-name-policy standard' disables extended PN checks,
    #    records INFO[PN_EXTENDED_CHECK_SKIPPED] in element.csv, and keeps info notice visible in non-verbose console!
    monkeypatch.setenv("GOSMART_DCK_PATIENT_NAME_POLICY", "strict")
    out_std = tmp_path / "out_std"
    res_std = runner.invoke(app, [str(dcm_path), "-o", str(out_std), "--patient-name-policy", "standard"])
    assert res_std.exit_code == 0
    plain_console = _strip_ansi(res_std.output)
    assert "info[PN_EXTENDED_CHECK_SKIPPED]" in plain_console
    assert "more diagnostics omitted from console" in plain_console

    std_csv = out_std / f"{sop_uid}.warn.element.csv"
    assert std_csv.is_file()
    with std_csv.open("r", encoding="utf-8", newline="") as handle:
        rows_std = list(csv.reader(handle))
    idx_std = {name: i for i, name in enumerate(rows_std[0])}
    pn_std = next(r for r in rows_std[1:] if r[idx_std["attribute_path"]] == "00100010")
    assert pn_std[idx_std["compliance_status"]] == "PASS"
    assert pn_std[idx_std["error_codes"]] == ""
    assert "INFO[PN_EXTENDED_CHECK_SKIPPED]" in pn_std[idx_std["finding_detail"]]
    assert "Yamada" not in pn_std[idx_std["finding_detail"]]


def test_cli_prioritizes_boundary_air_slice_warning_and_formats_monochrome1_diagnostics(
    tmp_path: Path,
) -> None:
    from pydicom.dataelem import DataElement

    series_dir = tmp_path / "series_edge"
    out_dir = tmp_path / "out_series"
    extra_tags = [
        (0x00080021, "DA", "20260101"),
        (0x00080022, "DA", "20260101"),
        (0x00080023, "DA", "20260101"),
        (0x00080031, "TM", "120000"),
        (0x00080032, "TM", "120000"),
        (0x00080033, "TM", "120000"),
        (0x00080070, "LO", "GoSmart"),
        (0x00080080, "LO", "TestClinic"),
        (0x00081030, "LO", "StudyDesc"),
        (0x0008103E, "LO", "SeriesDesc"),
        (0x00081090, "LO", "ModelX"),
        (0x00180015, "CS", "ABDOMEN"),
        (0x00180050, "DS", "5.0"),
        (0x00181020, "LO", "SW1"),
    ]
    for idx in range(1, 6):
        slice_path = _write_synthetic_ct(
            series_dir / f"slice_{idx:02d}.dcm",
            sop_instance_uid=f"1.2.840.113619.2.55.3.700.{idx}",
            series_uid="1.2.840.113619.2.55.3.700",
            instance_number=idx,
            all_black=(idx == 1),
        )
        ds = pydicom.dcmread(slice_path)
        for tag_int, vr, val in extra_tags:
            ds.add(DataElement(tag_int, vr, val))
        ds.save_as(slice_path)

    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=cfg)
    out_buf = io.StringIO()
    err_buf = io.StringIO()

    code = execute_cli_validation(
        input_folder=series_dir,
        output_folder=out_dir,
        verbose=False,
        settings=cfg,
        validator=validator,
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_buf, force_terminal=False, width=160),
        err_console=Console(file=err_buf, force_terminal=False, width=160),
    )

    assert code == 0
    console_text = out_buf.getvalue()
    log_text = (out_dir / "gosmart_dck_diagnostics.log").read_text(encoding="utf-8")

    # Summary panel exposes frame gate breakdown (G/S/B)
    assert "Frames: 5 (G:4 S:1 B:0)" in console_text

    # Stage 4 warning[BOUNDARY_AIR_SLICE] (retaining ALL_BLACK context) appears BEFORE bulk out-of-IOD warnings
    for rendered in (console_text, log_text):
        pos_air = rendered.find("warning[BOUNDARY_AIR_SLICE]")
        pos_ood = rendered.find("warning[STANDARD_ELEMENT_NOT_IN_IOD]")
        assert pos_air != -1
        assert pos_ood != -1
        assert pos_air < pos_ood
        assert "BOUNDARY_AIR_SLICE, ALL_BLACK" in rendered
        assert "is ALL_BLACK" in " ".join(rendered.split())
        assert "interior of a multi-slice series" not in rendered

    # Also verify high-signal warnings (e.g., MISSING_PART10_PREAMBLE) sort ahead of bulk out-of-IOD warnings
    hdrless_path = _write_synthetic_ct(
        tmp_path / "headerless_many_warns.dcm",
        sop_instance_uid="1.2.840.113619.2.55.3.702.1",
        headerless=True,
    )
    ds_hl = pydicom.dcmread(hdrless_path, force=True)
    for tag_int, vr, val in extra_tags:
        ds_hl.add(DataElement(tag_int, vr, val))
    pydicom.dcmwrite(hdrless_path, ds_hl, implicit_vr=True, little_endian=True, enforce_file_format=False)
    out_hl = io.StringIO()
    code_hl = execute_cli_validation(
        input_file=hdrless_path,
        output_folder=tmp_path / "out_hl",
        verbose=False,
        settings=cfg,
        validator=validator,
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_hl, force_terminal=False, width=160),
        err_console=Console(file=io.StringIO(), force_terminal=False, width=160),
    )
    assert code_hl == 0
    hl_text = out_hl.getvalue()
    assert hl_text.find("warning[MISSING_PART10_PREAMBLE]") < hl_text.find("warning[STANDARD_ELEMENT_NOT_IN_IOD]")

    # Polarity-aware MONOCHROME1 diagnostic wording for ALL_BLACK and ALL_WHITE
    mono_black_path = _write_synthetic_ct(
        tmp_path / "mono1_black.dcm",
        sop_instance_uid="1.2.840.113619.2.55.3.701.1",
    )
    ds_mb = pydicom.dcmread(mono_black_path)
    ds_mb.PhotometricInterpretation = "MONOCHROME1"
    ds_mb.BitsStored = 12
    ds_mb.HighBit = 11
    ds_mb.PixelRepresentation = 0
    ds_mb.PixelData = np.full((64, 64), 4095, dtype=np.uint16).tobytes()
    ds_mb.save_as(mono_black_path)

    out_mb = io.StringIO()
    code_mb = execute_cli_validation(
        input_file=mono_black_path,
        output_folder=tmp_path / "out_mb",
        settings=cfg,
        validator=validator,
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_mb, force_terminal=False, width=160),
        err_console=Console(file=io.StringIO(), force_terminal=False, width=160),
    )
    assert code_mb == 1
    mb_text = " ".join(out_mb.getvalue().split())
    mb_log = (tmp_path / "out_mb" / "gosmart_dck_diagnostics.log").read_text(encoding="utf-8")
    for rendered_mb in (mb_text, mb_log):
        assert "error[ALL_BLACK]" in rendered_mb
        assert "photometric=MONOCHROME1" in rendered_mb
        assert "maximum stored intensity under MONOCHROME1" in rendered_mb

    mono_white_path = _write_synthetic_ct(
        tmp_path / "mono1_white.dcm",
        sop_instance_uid="1.2.840.113619.2.55.3.701.2",
    )
    ds_mw = pydicom.dcmread(mono_white_path)
    ds_mw.PhotometricInterpretation = "MONOCHROME1"
    ds_mw.BitsStored = 12
    ds_mw.HighBit = 11
    ds_mw.PixelRepresentation = 0
    ds_mw.PixelData = np.zeros((64, 64), dtype=np.uint16).tobytes()
    ds_mw.save_as(mono_white_path)

    out_mw = io.StringIO()
    code_mw = execute_cli_validation(
        input_file=mono_white_path,
        output_folder=tmp_path / "out_mw",
        settings=cfg,
        validator=validator,
        report_writer=CsvReportWriterService(settings=cfg),
        console=Console(file=out_mw, force_terminal=False, width=160),
        err_console=Console(file=io.StringIO(), force_terminal=False, width=160),
    )
    assert code_mw == 1
    mw_text = " ".join(out_mw.getvalue().split())
    mw_log = (tmp_path / "out_mw" / "gosmart_dck_diagnostics.log").read_text(encoding="utf-8")
    for rendered_mw in (mw_text, mw_log):
        assert "error[ALL_WHITE]" in rendered_mw
        assert "photometric=MONOCHROME1" in rendered_mw
        assert "minimum stored intensity under MONOCHROME1" in rendered_mw
