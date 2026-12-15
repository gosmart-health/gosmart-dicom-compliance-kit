"""Live integration tests validating the MR DICOM failure corpus against ds.gosmart.health."""

import io
from pathlib import Path

import pytest
from rich.console import Console

from gosmart_dck.cli.commands import execute_cli_validation
from gosmart_dck.core.config import PatientNamePolicy, Settings
from gosmart_dck.model.pixel import DecodeStatus, DefectCode, GateStatus
from gosmart_dck.model.validation import ComplianceStatus, ValidationOptions
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.dictionary_service import HttpDictionaryClient, InMemoryDictionaryCache
from tests.harness.mr_failure_generator import (
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SAMPLE_MR_DIR,
    GenerationManifest,
    generate_mr_failure_corpus,
)


@pytest.fixture(scope="module")
def live_mr_dictionary() -> InMemoryDictionaryCache:
    """Cached live HttpDictionaryClient targeting https://ds.gosmart.health."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    http_client = HttpDictionaryClient(settings=settings)
    return InMemoryDictionaryCache(http_client, ttl_sec=600)


@pytest.fixture(scope="module")
def generated_corpus() -> GenerationManifest:
    """Generate persistent MR failure fixtures in ./tmp/dicom-failure-fixtures/ without deleting them."""
    return generate_mr_failure_corpus(
        sample_dir=DEFAULT_SAMPLE_MR_DIR,
        output_dir=DEFAULT_OUTPUT_DIR,
    )


def _elem_codes(res) -> set[str]:
    return {code for row in res.element_assessments for code in row.error_codes}


@pytest.mark.integration
def test_live_sample_mr_baseline_and_core_extended_corpus(
    live_mr_dictionary: InMemoryDictionaryCache,
    generated_corpus: GenerationManifest,
) -> None:
    out_dir = Path(generated_corpus.output_dir)
    by_id = {spec.scenario_id: out_dir / spec.relative_path for spec in generated_corpus.fixtures}

    std_settings = Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD)  # type: ignore[call-arg]
    strict_settings = Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STRICT)  # type: ignore[call-arg]
    std_val = ComplianceValidator(dictionary_client=live_mr_dictionary, settings=std_settings)
    strict_val = ComplianceValidator(dictionary_client=live_mr_dictionary, settings=strict_settings)

    # 1. Clean baseline IM_0001.dcm
    baseline = std_val.validate_file(DEFAULT_SAMPLE_MR_DIR / "IM_0001.dcm", ValidationOptions(run_id="live-base"))
    assert baseline.part10.valid is True
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in baseline.iod_assessments)
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in baseline.element_assessments)
    assert all(f.gate_status == GateStatus.GOOD for f in baseline.frame_assessments)

    # 2. Core: Module & Conditional scenarios
    mod01 = std_val.validate_file(by_id["MOD-01"], ValidationOptions(run_id="live-mod01"))
    assert any(
        r.container_name == "Frame of Reference" and r.compliance_status == ComplianceStatus.FAIL
        for r in mod01.iod_assessments
    )
    assert {"MISSING_TYPE_1", "MISSING_TYPE_2"}.issubset(_elem_codes(mod01))

    assert "MISSING_TYPE_1" in _elem_codes(
        std_val.validate_file(by_id["MOD-02"], ValidationOptions(run_id="live-mod02"))
    )
    assert "EMPTY_TYPE_1_VALUE" in _elem_codes(
        std_val.validate_file(by_id["MOD-03"], ValidationOptions(run_id="live-mod03"))
    )

    # Live dictionary returns structured conditions for InversionTime (2C) & VOI LUT (1C) + Stage 2 Contrast/Bolus FAIL
    mod04 = std_val.validate_file(by_id["MOD-04"], ValidationOptions(run_id="live-mod04"))
    assert any(
        r.container_name == "Contrast/Bolus" and r.compliance_status == ComplianceStatus.FAIL
        for r in mod04.iod_assessments
    )
    assert any(
        r.attribute_path == "00180082"
        and r.compliance_status == ComplianceStatus.FAIL
        and "MISSING_TYPE_2C" in r.error_codes
        for r in mod04.element_assessments
    )
    assert any(
        r.attribute_path == "00180010"
        and r.compliance_status == ComplianceStatus.FAIL
        and "MISSING_TYPE_2" in r.error_codes
        for r in mod04.element_assessments
    )

    mod05a = std_val.validate_file(by_id["MOD-05a"], ValidationOptions(run_id="live-mod05a"))
    assert any(
        r.attribute_path == "00281051"
        and r.compliance_status == ComplianceStatus.FAIL
        and "MISSING_TYPE_1C" in r.error_codes
        for r in mod05a.element_assessments
    )

    mod05b = std_val.validate_file(by_id["MOD-05b"], ValidationOptions(run_id="live-mod05b"))
    assert any(
        r.attribute_path == "00281051"
        and r.compliance_status == ComplianceStatus.FAIL
        and "EMPTY_TYPE_1_VALUE" in r.error_codes
        for r in mod05b.element_assessments
    )

    mod05c = std_val.validate_file(by_id["MOD-05c"], ValidationOptions(run_id="live-mod05c"))
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in mod05c.element_assessments)
    assert not any(
        r.module_or_macro == "VOI LUT" and r.compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED
        for r in mod05c.element_assessments
    )

    assert "MISSING_TYPE_2" in _elem_codes(
        std_val.validate_file(by_id["MOD-06a"], ValidationOptions(run_id="live-mod06a"))
    )
    mod06b = std_val.validate_file(by_id["MOD-06b"], ValidationOptions(run_id="live-mod06b"))
    mod06b_sd = next(r for r in mod06b.element_assessments if r.attribute_path == "00080020")
    assert mod06b_sd.compliance_status == ComplianceStatus.PASS
    assert mod06b_sd.error_codes == ()
    assert mod06b_sd.finding_detail == "Present with zero-length value (permitted for Type 2)."

    # 3. Core: Element, PatientName Policy & Sequence scenarios
    assert "VR_MISMATCH" in _elem_codes(std_val.validate_file(by_id["ELM-01"], ValidationOptions(run_id="live-elm01")))
    assert "VM_MISMATCH" in _elem_codes(std_val.validate_file(by_id["ELM-02"], ValidationOptions(run_id="live-elm02")))
    assert "VM_MISMATCH" in _elem_codes(std_val.validate_file(by_id["ELM-03"], ValidationOptions(run_id="live-elm03")))

    elm04a_std = std_val.validate_file(by_id["ELM-04a"], ValidationOptions(run_id="live-e04a-std"))
    assert any(n.code == "PN_EXTENDED_CHECK_SKIPPED" for n in elm04a_std.info_notices)
    assert "PN_MISSING_FULL_NAME" not in _elem_codes(elm04a_std)
    assert any(
        r.attribute_path == "00100010" and "INFO[PN_EXTENDED_CHECK_SKIPPED]" in r.finding_detail
        for r in elm04a_std.element_assessments
    )

    # Per-call ValidationOptions override enforces strict checks even on a standard-configured validator
    elm04c_override = std_val.validate_file(
        by_id["ELM-04c"],
        ValidationOptions(run_id="live-e04c-ov", patient_name_policy=PatientNamePolicy.STRICT),
    )
    assert "PN_MISSING_PHONETIC_GROUP" in _elem_codes(elm04c_override)

    elm04a_strict = strict_val.validate_file(by_id["ELM-04a"], ValidationOptions(run_id="live-e04a-str"))
    assert {"PN_MISSING_FULL_NAME", "PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"}.issubset(
        _elem_codes(elm04a_strict)
    )

    elm04b_strict = strict_val.validate_file(by_id["ELM-04b"], ValidationOptions(run_id="live-e04b-str"))
    assert "PN_MISSING_FULL_NAME" not in _elem_codes(elm04b_strict)
    assert {"PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"}.issubset(_elem_codes(elm04b_strict))

    elm04c_strict = strict_val.validate_file(by_id["ELM-04c"], ValidationOptions(run_id="live-e04c-str"))
    assert "PN_MISSING_IDEOGRAPHIC_GROUP" not in _elem_codes(elm04c_strict)
    assert "PN_MISSING_PHONETIC_GROUP" in _elem_codes(elm04c_strict)

    elm04d = std_val.validate_file(by_id["ELM-04d"], ValidationOptions(run_id="live-e04d"))
    assert {"PN_TOO_MANY_GROUPS", "PN_TOO_MANY_COMPONENTS"}.issubset(_elem_codes(elm04d))

    assert "MISSING_TYPE_1" in _elem_codes(
        std_val.validate_file(by_id["SEQ-01"], ValidationOptions(run_id="live-seq01"))
    )
    assert "MISSING_TYPE_1" in _elem_codes(
        std_val.validate_file(by_id["SEQ-02"], ValidationOptions(run_id="live-seq02"))
    )
    assert "EMPTY_TYPE_1_VALUE" in _elem_codes(
        std_val.validate_file(by_id["SEQ-03"], ValidationOptions(run_id="live-seq03"))
    )

    # 4. Core: Pixel scenarios
    pix01 = std_val.validate_file(by_id["PIX-01"], ValidationOptions(run_id="live-pix01"))
    assert pix01.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.ALL_WHITE in pix01.frame_assessments[0].defect_codes

    pix02 = std_val.validate_file(by_id["PIX-02"], ValidationOptions(run_id="live-pix02"))
    assert pix02.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.ALL_BLACK in pix02.frame_assessments[0].defect_codes

    pix03 = std_val.validate_file(by_id["PIX-03"], ValidationOptions(run_id="live-pix03"))
    assert pix03.frame_assessments[0].decode_status == DecodeStatus.ERROR
    assert pix03.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.DECODE_FAILURE in pix03.frame_assessments[0].defect_codes

    # 5. Extended: Part-10, IOD, Element & Pixel scenarios
    p10_01 = std_val.validate_file(by_id["P10-01"], ValidationOptions(run_id="live-p1001"))
    assert p10_01.part10.has_dicm_magic is False
    assert {"MISSING_PART10_PREAMBLE", "MISSING_FILE_META_HEADER"}.issubset({f.code for f in p10_01.part10.findings})

    p10_02 = std_val.validate_file(by_id["P10-02"], ValidationOptions(run_id="live-p1002"))
    assert "MEDIA_STORAGE_SOP_INSTANCE_MISMATCH" in {f.code for f in p10_02.part10.findings}

    p10_03 = std_val.validate_file(by_id["P10-03"], ValidationOptions(run_id="live-p1003"))
    assert "MISSING_REQUIRED_META_TAG" in {f.code for f in p10_03.part10.findings}

    iod01 = std_val.validate_file(by_id["IOD-01"], ValidationOptions(run_id="live-iod01"))
    assert any(
        r.ciod_name == "UNRECOGNIZED_SOP_CLASS" and r.compliance_status == ComplianceStatus.FAIL
        for r in iod01.iod_assessments
    )

    iod02 = std_val.validate_file(by_id["IOD-02"], ValidationOptions(run_id="live-iod02"))
    assert any(
        r.container_name == "Clinical Trial Subject" and r.compliance_status == ComplianceStatus.FAIL
        for r in iod02.iod_assessments
    )
    assert {"MISSING_TYPE_1", "MISSING_TYPE_2"}.issubset(_elem_codes(iod02))

    elm05 = std_val.validate_file(by_id["ELM-05"], ValidationOptions(run_id="live-elm05"))
    assert {"INVALID_VR_FORMAT", "INVALID_UID_FORMAT"}.issubset(_elem_codes(elm05))

    assert "MAX_LENGTH_EXCEEDED" in _elem_codes(
        std_val.validate_file(by_id["ELM-06"], ValidationOptions(run_id="live-elm06"))
    )
    elm07 = std_val.validate_file(by_id["ELM-07"], ValidationOptions(run_id="live-elm07"))
    elm07_sex = next(r for r in elm07.element_assessments if r.attribute_path == "00100040")
    assert elm07_sex.compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in elm07_sex.error_codes
    assert "[REDACTED]" in elm07_sex.finding_detail
    assert "'X'" not in elm07_sex.finding_detail
    assert "ENUMERATED_VALUE_VIOLATION" in (elm07.csv_streams.element_csv or "")
    assert "VM_MISMATCH" in _elem_codes(std_val.validate_file(by_id["ELM-08"], ValidationOptions(run_id="live-elm08")))
    assert "PRIVATE_TAG_UNRESERVED" in _elem_codes(
        std_val.validate_file(by_id["ELM-09"], ValidationOptions(run_id="live-elm09"))
    )
    assert "STANDARD_ELEMENT_NOT_IN_IOD" in _elem_codes(
        std_val.validate_file(by_id["ELM-10"], ValidationOptions(run_id="live-elm10"))
    )
    assert "CHARSET_DECODE_ERROR" in _elem_codes(
        std_val.validate_file(by_id["ELM-11"], ValidationOptions(run_id="live-elm11"))
    )

    assert (
        DefectCode.UNIFORM_GRAY
        in std_val.validate_file(by_id["PIX-04"], ValidationOptions(run_id="live-pix04"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.WHITE_NOISE
        in std_val.validate_file(by_id["PIX-05"], ValidationOptions(run_id="live-pix05"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.HORIZONTAL_SYNC_ERROR
        in std_val.validate_file(by_id["PIX-06"], ValidationOptions(run_id="live-pix06"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.DIMENSION_MISMATCH
        in std_val.validate_file(by_id["PIX-07"], ValidationOptions(run_id="live-pix07"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.ALL_BLACK
        in std_val.validate_file(by_id["PIX-08a"], ValidationOptions(run_id="live-pix08a"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.ALL_WHITE
        in std_val.validate_file(by_id["PIX-08b"], ValidationOptions(run_id="live-pix08b"))
        .frame_assessments[0]
        .defect_codes
    )

    pix09a = std_val.validate_batch(by_id["PIX-09a"], ValidationOptions(run_id="live-pix09a"))
    assert pix09a.quality_gate_summary.bad_count == 0
    assert pix09a.quality_gate_summary.suspect_count == 1
    assert any(
        f.gate_status == GateStatus.SUSPECT and f.defect_codes == (DefectCode.BOUNDARY_AIR_SLICE, DefectCode.ALL_BLACK)
        for r in pix09a.file_results
        for f in r.frame_assessments
    )

    pix09b = std_val.validate_batch(by_id["PIX-09b"], ValidationOptions(run_id="live-pix09b"))
    assert pix09b.quality_gate_summary.bad_count == 1
    assert any(
        f.gate_status == GateStatus.BAD and DefectCode.ALL_BLACK in f.defect_codes
        for r in pix09b.file_results
        for f in r.frame_assessments
    )


@pytest.mark.integration
def test_live_cli_compiler_diagnostics_and_log_on_failure_fixtures(
    live_mr_dictionary: InMemoryDictionaryCache,
    generated_corpus: GenerationManifest,
) -> None:
    corpus_dir = Path(generated_corpus.output_dir)
    report_dir = corpus_dir / "_cli_verify_reports"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        ALLOWED_INPUT_DIRS=(str(corpus_dir),),
        PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD,
    )
    validator = ComplianceValidator(dictionary_client=live_mr_dictionary, settings=settings)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    code = execute_cli_validation(
        input_file=corpus_dir / "core_02_mod02_missing_type1_scanning_sequence.dcm",
        output_folder=report_dir,
        verbose=True,
        settings=settings,
        validator=validator,
        console=Console(file=out_buf, no_color=True, width=160),
        err_console=Console(file=err_buf, no_color=True, width=160),
    )

    assert code == 1
    diag_log = report_dir / "gosmart_dck_diagnostics.log"
    assert diag_log.is_file()
    log_text = diag_log.read_text(encoding="utf-8")
    console_text = out_buf.getvalue()

    for rendered in (console_text, log_text):
        assert "error[MISSING_TYPE_1]" in rendered
        assert "info[PN_EXTENDED_CHECK_SKIPPED]" in rendered
        assert "= help:" in rendered
