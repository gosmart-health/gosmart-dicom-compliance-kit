"""Offline unit tests for the MR DICOM failure corpus generator and 4-stage detection."""

import io
import json
from pathlib import Path

import pydicom
from models.dictionary import (
    CiodSpecification,
    ConditionExpr,
    ConditionOperator,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from rich.console import Console

from gosmart_dck.cli.commands import execute_cli_validation
from gosmart_dck.core.config import PatientNamePolicy, Settings
from gosmart_dck.model.pixel import DecodeStatus, DefectCode, GateStatus
from gosmart_dck.model.validation import ComplianceStatus, DiagnosticSeverity, ValidationOptions
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.dictionary_service import MockDictionaryClient
from tests.harness.mr_failure_generator import (
    DEFAULT_SAMPLE_MR_DIR,
    _snapshot_source_hashes,
    generate_mr_failure_corpus,
)

MR_SOP_CLASS_UID = "1.2.840.10008.5.1.4.1.1.4"

EXPECTED_CORE_IDS = {
    "MOD-01",
    "MOD-02",
    "MOD-03",
    "MOD-04",
    "MOD-05a",
    "MOD-05b",
    "MOD-05c",
    "MOD-06a",
    "MOD-06b",
    "ELM-01",
    "ELM-02",
    "ELM-03",
    "ELM-04a",
    "ELM-04b",
    "ELM-04c",
    "ELM-04d",
    "SEQ-01",
    "SEQ-02",
    "SEQ-03",
    "PIX-01",
    "PIX-02",
    "PIX-03",
}

EXPECTED_EXTENDED_IDS = {
    "P10-01",
    "P10-02",
    "P10-03",
    "IOD-01",
    "IOD-02",
    "ELM-05",
    "ELM-06",
    "ELM-07",
    "ELM-08",
    "ELM-09",
    "ELM-10",
    "ELM-11",
    "PIX-04",
    "PIX-05",
    "PIX-06",
    "PIX-07",
    "PIX-08a",
    "PIX-08b",
    "PIX-09a",
    "PIX-09b",
}


def _build_offline_mr_dictionary() -> MockDictionaryClient:
    """Offline MR Image CIOD dictionary with structured conditions, enums, and CID rules."""
    ciod = CiodSpecification(
        sop_class_uid=MR_SOP_CLASS_UID,
        ciod_id="mr-image",
        ciod_name="MR Image",
        modules=(
            ModuleUsageSpec(
                module_id="patient",
                module_name="Patient",
                information_entity="Patient",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="clinical-trial-subject",
                module_name="Clinical Trial Subject",
                information_entity="Patient",
                usage=resolve_module_usage("U"),
            ),
            ModuleUsageSpec(
                module_id="general-study",
                module_name="General Study",
                information_entity="Study",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="general-series",
                module_name="General Series",
                information_entity="Series",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="frame-of-reference",
                module_name="Frame of Reference",
                information_entity="FrameOfReference",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="contrast-bolus",
                module_name="Contrast/Bolus",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                conditional_statement="Required if contrast media was used in this image",
            ),
            ModuleUsageSpec(
                module_id="voi-lut",
                module_name="VOI LUT",
                information_entity="Image",
                usage=resolve_module_usage("U"),
            ),
            ModuleUsageSpec(
                module_id="general-image",
                module_name="General Image",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="image-plane",
                module_name="Image Plane",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="image-pixel",
                module_name="Image Pixel",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="mr-image",
                module_name="MR Image",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
            ModuleUsageSpec(
                module_id="sop-common",
                module_name="SOP Common",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
        ),
    )

    container_elements = {
        "patient": (
            ElementRequirementSpec(
                path="patient:00100010", tag="00100010", requirement_type="2", keyword="PatientName"
            ),
            ElementRequirementSpec(path="patient:00100020", tag="00100020", requirement_type="2", keyword="PatientID"),
            ElementRequirementSpec(path="patient:00100040", tag="00100040", requirement_type="2", keyword="PatientSex"),
        ),
        "clinical-trial-subject": (
            ElementRequirementSpec(
                path="clinical-trial-subject:00120010",
                tag="00120010",
                requirement_type="1",
                keyword="ClinicalTrialSponsorName",
            ),
            ElementRequirementSpec(
                path="clinical-trial-subject:00120020",
                tag="00120020",
                requirement_type="1",
                keyword="ClinicalTrialProtocolID",
            ),
            ElementRequirementSpec(
                path="clinical-trial-subject:00120021",
                tag="00120021",
                requirement_type="2",
                keyword="ClinicalTrialProtocolName",
            ),
            ElementRequirementSpec(
                path="clinical-trial-subject:00120022",
                tag="00120022",
                requirement_type="3",
                keyword="IssuerOfClinicalTrialProtocolID",
            ),
        ),
        "general-study": (
            ElementRequirementSpec(
                path="general-study:0020000D", tag="0020000D", requirement_type="1", keyword="StudyInstanceUID"
            ),
            ElementRequirementSpec(
                path="general-study:00080020", tag="00080020", requirement_type="2", keyword="StudyDate"
            ),
            ElementRequirementSpec(
                path="general-study:00080030", tag="00080030", requirement_type="2", keyword="StudyTime"
            ),
            ElementRequirementSpec(
                path="general-study:00080050", tag="00080050", requirement_type="2", keyword="AccessionNumber"
            ),
            ElementRequirementSpec(
                path="general-study:00080096",
                tag="00080096",
                requirement_type="3",
                keyword="ReferringPhysicianIdentificationSequence",
            ),
            ElementRequirementSpec(
                path="general-study:00080096:00401101",
                tag="00401101",
                requirement_type="1",
                keyword="PersonIdentificationCodeSequence",
            ),
            ElementRequirementSpec(
                path="general-study:00081030", tag="00081030", requirement_type="3", keyword="StudyDescription"
            ),
            ElementRequirementSpec(
                path="general-study:00081032", tag="00081032", requirement_type="3", keyword="ProcedureCodeSequence"
            ),
            ElementRequirementSpec(
                path="general-study:00081032:00080100", tag="00080100", requirement_type="1", keyword="CodeValue"
            ),
            ElementRequirementSpec(
                path="general-study:00081032:00080102",
                tag="00080102",
                requirement_type="1",
                keyword="CodingSchemeDesignator",
            ),
            ElementRequirementSpec(
                path="general-study:00081032:00080104", tag="00080104", requirement_type="1", keyword="CodeMeaning"
            ),
            ElementRequirementSpec(
                path="general-study:00081110", tag="00081110", requirement_type="3", keyword="ReferencedStudySequence"
            ),
            ElementRequirementSpec(
                path="general-study:00081110:00081150",
                tag="00081150",
                requirement_type="1",
                keyword="ReferencedSOPClassUID",
            ),
            ElementRequirementSpec(
                path="general-study:00081110:00081155",
                tag="00081155",
                requirement_type="1",
                keyword="ReferencedSOPInstanceUID",
            ),
        ),
        "general-series": (
            ElementRequirementSpec(
                path="general-series:00080060", tag="00080060", requirement_type="1", keyword="Modality"
            ),
            ElementRequirementSpec(
                path="general-series:0020000E", tag="0020000E", requirement_type="1", keyword="SeriesInstanceUID"
            ),
        ),
        "frame-of-reference": (
            ElementRequirementSpec(
                path="frame-of-reference:00200052",
                tag="00200052",
                requirement_type="1",
                keyword="FrameOfReferenceUID",
            ),
            ElementRequirementSpec(
                path="frame-of-reference:00201040",
                tag="00201040",
                requirement_type="2",
                keyword="PositionReferenceIndicator",
            ),
        ),
        "contrast-bolus": (
            ElementRequirementSpec(
                path="contrast-bolus:00180010",
                tag="00180010",
                requirement_type="2",
                keyword="ContrastBolusAgent",
            ),
            ElementRequirementSpec(
                path="contrast-bolus:00181040",
                tag="00181040",
                requirement_type="3",
                keyword="ContrastBolusRoute",
            ),
        ),
        "voi-lut": (
            ElementRequirementSpec(
                path="voi-lut:00281050",
                tag="00281050",
                requirement_type="1C",
                keyword="WindowCenter",
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.NOT,
                    children=(ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00283010"),),
                ),
            ),
            ElementRequirementSpec(
                path="voi-lut:00281051",
                tag="00281051",
                requirement_type="1C",
                keyword="WindowWidth",
                structured_condition=ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00281050"),
            ),
            ElementRequirementSpec(
                path="voi-lut:00283010",
                tag="00283010",
                requirement_type="1C",
                keyword="VOILUTSequence",
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.NOT,
                    children=(ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00281050"),),
                ),
            ),
            ElementRequirementSpec(
                path="voi-lut:00283010:00283002",
                tag="00283002",
                requirement_type="1",
                keyword="LUTDescriptor",
            ),
            ElementRequirementSpec(
                path="voi-lut:00283010:00283006",
                tag="00283006",
                requirement_type="1",
                keyword="LUTData",
            ),
        ),
        "general-image": (
            ElementRequirementSpec(
                path="general-image:00200013", tag="00200013", requirement_type="2", keyword="InstanceNumber"
            ),
            ElementRequirementSpec(
                path="general-image:00080023",
                tag="00080023",
                requirement_type="2C",
                keyword="ContentDate",
                conditional_statement=(
                    "Required if image is part of a Series in which the images are temporally related."
                ),
            ),
        ),
        "image-plane": (
            ElementRequirementSpec(
                path="image-plane:00200032", tag="00200032", requirement_type="1", keyword="ImagePositionPatient"
            ),
        ),
        "image-pixel": (
            ElementRequirementSpec(
                path="image-pixel:00280002", tag="00280002", requirement_type="1", keyword="SamplesPerPixel"
            ),
            ElementRequirementSpec(
                path="image-pixel:00280004", tag="00280004", requirement_type="1", keyword="PhotometricInterpretation"
            ),
            ElementRequirementSpec(path="image-pixel:00280010", tag="00280010", requirement_type="1", keyword="Rows"),
            ElementRequirementSpec(
                path="image-pixel:00280011", tag="00280011", requirement_type="1", keyword="Columns"
            ),
            ElementRequirementSpec(
                path="image-pixel:00280100", tag="00280100", requirement_type="1", keyword="BitsAllocated"
            ),
            ElementRequirementSpec(
                path="image-pixel:00280101", tag="00280101", requirement_type="1", keyword="BitsStored"
            ),
            ElementRequirementSpec(
                path="image-pixel:00280102", tag="00280102", requirement_type="1", keyword="HighBit"
            ),
            ElementRequirementSpec(
                path="image-pixel:00280103", tag="00280103", requirement_type="1", keyword="PixelRepresentation"
            ),
            ElementRequirementSpec(
                path="image-pixel:7FE00010", tag="7FE00010", requirement_type="1", keyword="PixelData"
            ),
        ),
        "mr-image": (
            ElementRequirementSpec(path="mr-image:00080008", tag="00080008", requirement_type="1", keyword="ImageType"),
            ElementRequirementSpec(
                path="mr-image:00180020", tag="00180020", requirement_type="1", keyword="ScanningSequence"
            ),
            ElementRequirementSpec(
                path="mr-image:00180082",
                tag="00180082",
                requirement_type="2C",
                keyword="InversionTime",
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.TAG_EQUALS,
                    tag="00180020",
                    value="IR",
                ),
            ),
            ElementRequirementSpec(
                path="mr-image:00181620", tag="00181620", requirement_type="3", keyword="VerticesOfThePolygonalShutter"
            ),
        ),
        "sop-common": (
            ElementRequirementSpec(
                path="sop-common:00080016", tag="00080016", requirement_type="1", keyword="SOPClassUID"
            ),
            ElementRequirementSpec(
                path="sop-common:00080018", tag="00080018", requirement_type="1", keyword="SOPInstanceUID"
            ),
        ),
    }

    elements = {
        "00080005": ElementDictionaryEntry(
            tag="00080005", keyword="SpecificCharacterSet", allowed_vrs=("CS",), vm_spec="1-n"
        ),
        "00080008": ElementDictionaryEntry(tag="00080008", keyword="ImageType", allowed_vrs=("CS",), vm_spec="2-n"),
        "00080016": ElementDictionaryEntry(tag="00080016", keyword="SOPClassUID", allowed_vrs=("UI",), vm_spec="1"),
        "00080018": ElementDictionaryEntry(tag="00080018", keyword="SOPInstanceUID", allowed_vrs=("UI",), vm_spec="1"),
        "00080020": ElementDictionaryEntry(tag="00080020", keyword="StudyDate", allowed_vrs=("DA",), vm_spec="1"),
        "00080023": ElementDictionaryEntry(tag="00080023", keyword="ContentDate", allowed_vrs=("DA",), vm_spec="1"),
        "00080030": ElementDictionaryEntry(tag="00080030", keyword="StudyTime", allowed_vrs=("TM",), vm_spec="1"),
        "00080050": ElementDictionaryEntry(tag="00080050", keyword="AccessionNumber", allowed_vrs=("SH",), vm_spec="1"),
        "00080060": ElementDictionaryEntry(tag="00080060", keyword="Modality", allowed_vrs=("CS",), vm_spec="1"),
        "00080096": ElementDictionaryEntry(
            tag="00080096", keyword="ReferringPhysicianIdentificationSequence", allowed_vrs=("SQ",), vm_spec="1"
        ),
        "00081030": ElementDictionaryEntry(
            tag="00081030", keyword="StudyDescription", allowed_vrs=("LO",), vm_spec="1"
        ),
        "00081032": ElementDictionaryEntry(
            tag="00081032", keyword="ProcedureCodeSequence", allowed_vrs=("SQ",), vm_spec="1", cid="CID 100"
        ),
        "00081110": ElementDictionaryEntry(
            tag="00081110", keyword="ReferencedStudySequence", allowed_vrs=("SQ",), vm_spec="1"
        ),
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
        "00100040": ElementDictionaryEntry(
            tag="00100040",
            keyword="PatientSex",
            allowed_vrs=("CS",),
            vm_spec="1",
            enumerated_values=("F", "M", "O"),
        ),
        "00101010": ElementDictionaryEntry(tag="00101010", keyword="PatientAge", allowed_vrs=("AS",), vm_spec="1"),
        "00180010": ElementDictionaryEntry(
            tag="00180010", keyword="ContrastBolusAgent", allowed_vrs=("LO",), vm_spec="1"
        ),
        "00180020": ElementDictionaryEntry(
            tag="00180020", keyword="ScanningSequence", allowed_vrs=("CS",), vm_spec="1-n"
        ),
        "00180060": ElementDictionaryEntry(tag="00180060", keyword="KVP", allowed_vrs=("DS",), vm_spec="1"),
        "00180082": ElementDictionaryEntry(tag="00180082", keyword="InversionTime", allowed_vrs=("DS",), vm_spec="1"),
        "00181040": ElementDictionaryEntry(
            tag="00181040", keyword="ContrastBolusRoute", allowed_vrs=("LO",), vm_spec="1"
        ),
        "00181620": ElementDictionaryEntry(
            tag="00181620", keyword="VerticesOfThePolygonalShutter", allowed_vrs=("IS",), vm_spec="2-2n"
        ),
        "00281050": ElementDictionaryEntry(tag="00281050", keyword="WindowCenter", allowed_vrs=("DS",), vm_spec="1-n"),
        "00281051": ElementDictionaryEntry(tag="00281051", keyword="WindowWidth", allowed_vrs=("DS",), vm_spec="1-n"),
        "00283002": ElementDictionaryEntry(
            tag="00283002", keyword="LUTDescriptor", allowed_vrs=("US", "SS"), vm_spec="3"
        ),
        "00283006": ElementDictionaryEntry(tag="00283006", keyword="LUTData", allowed_vrs=("US", "OW"), vm_spec="1-n"),
        "00283010": ElementDictionaryEntry(tag="00283010", keyword="VOILUTSequence", allowed_vrs=("SQ",), vm_spec="1"),
        "0020000D": ElementDictionaryEntry(
            tag="0020000D", keyword="StudyInstanceUID", allowed_vrs=("UI",), vm_spec="1"
        ),
        "0020000E": ElementDictionaryEntry(
            tag="0020000E", keyword="SeriesInstanceUID", allowed_vrs=("UI",), vm_spec="1"
        ),
        "00200032": ElementDictionaryEntry(
            tag="00200032", keyword="ImagePositionPatient", allowed_vrs=("DS",), vm_spec="3"
        ),
        "00401101": ElementDictionaryEntry(
            tag="00401101", keyword="PersonIdentificationCodeSequence", allowed_vrs=("SQ",), vm_spec="1"
        ),
    }

    context_groups = {
        "CID 100": ContextGroupSpecification(
            cid="100",
            name="MR Procedure Codes",
            is_extensible=True,
            concepts=frozenset({("DCM", "MRBRAIN")}),
        )
    }

    return MockDictionaryClient(
        dictionary_version="2026a-mr-offline",
        ciods={MR_SOP_CLASS_UID: ciod},
        container_elements=container_elements,
        elements=elements,
        context_groups=context_groups,
    )


def _all_element_codes(res) -> set[str]:
    return {code for row in res.element_assessments for code in row.error_codes}


def test_generator_preserves_sources_and_writes_self_describing_manifest(tmp_path: Path) -> None:
    before_hashes = _snapshot_source_hashes(DEFAULT_SAMPLE_MR_DIR)
    out_dir = tmp_path / "corpus"

    manifest = generate_mr_failure_corpus(sample_dir=DEFAULT_SAMPLE_MR_DIR, output_dir=out_dir)

    after_hashes = _snapshot_source_hashes(DEFAULT_SAMPLE_MR_DIR)
    assert after_hashes == before_hashes
    assert manifest.source_sha256 == before_hashes

    manifest_file = out_dir / "manifest.json"
    assert manifest_file.is_file()
    raw_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    scenario_ids = {f["scenario_id"] for f in raw_manifest["fixtures"]}
    assert scenario_ids == (EXPECTED_CORE_IDS | EXPECTED_EXTENDED_IDS)

    all_uids: list[str] = []
    for entry in raw_manifest["fixtures"]:
        target = out_dir / entry["relative_path"]
        assert target.exists()
        assert entry["scenario_id"].lower().replace("-", "")[:4] in entry["relative_path"].replace("_", "")
        all_uids.extend(entry["sop_instance_uids"])
    assert len(all_uids) == len(set(all_uids))


def test_offline_detection_covers_all_core_and_extended_failure_scenarios(tmp_path: Path) -> None:
    out_dir = tmp_path / "corpus"
    manifest = generate_mr_failure_corpus(sample_dir=DEFAULT_SAMPLE_MR_DIR, output_dir=out_dir)
    by_id = {spec.scenario_id: out_dir / spec.relative_path for spec in manifest.fixtures}

    mock_dict = _build_offline_mr_dictionary()
    std_validator = ComplianceValidator(
        dictionary_client=mock_dict,
        settings=Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD),  # type: ignore[call-arg]
    )
    strict_validator = ComplianceValidator(
        dictionary_client=mock_dict,
        settings=Settings(_env_file=None, PATIENT_NAME_POLICY=PatientNamePolicy.STRICT),  # type: ignore[call-arg]
    )

    # Baseline clean check
    baseline = std_validator.validate_file(DEFAULT_SAMPLE_MR_DIR / "IM_0001.dcm", ValidationOptions(run_id="base"))
    assert baseline.part10.valid is True
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in baseline.iod_assessments)
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in baseline.element_assessments)
    assert all(f.gate_status == GateStatus.GOOD for f in baseline.frame_assessments)

    # Core: MOD-01..06
    mod01 = std_validator.validate_file(by_id["MOD-01"], ValidationOptions(run_id="mod01"))
    assert any(
        r.container_name == "Frame of Reference" and r.compliance_status == ComplianceStatus.FAIL
        for r in mod01.iod_assessments
    )
    assert {"MISSING_TYPE_1", "MISSING_TYPE_2"}.issubset(_all_element_codes(mod01))

    mod02 = std_validator.validate_file(by_id["MOD-02"], ValidationOptions(run_id="mod02"))
    assert "MISSING_TYPE_1" in _all_element_codes(mod02)

    mod03 = std_validator.validate_file(by_id["MOD-03"], ValidationOptions(run_id="mod03"))
    assert "EMPTY_TYPE_1_VALUE" in _all_element_codes(mod03)

    mod04 = std_validator.validate_file(by_id["MOD-04"], ValidationOptions(run_id="mod04"))
    assert any(
        r.container_name == "Contrast/Bolus" and r.compliance_status == ComplianceStatus.FAIL
        for r in mod04.iod_assessments
    )
    assert {"MISSING_TYPE_2C", "MISSING_TYPE_2"}.issubset(_all_element_codes(mod04))

    mod05a = std_validator.validate_file(by_id["MOD-05a"], ValidationOptions(run_id="mod05a"))
    assert "MISSING_TYPE_1C" in _all_element_codes(mod05a)

    mod05b = std_validator.validate_file(by_id["MOD-05b"], ValidationOptions(run_id="mod05b"))
    assert "EMPTY_TYPE_1_VALUE" in _all_element_codes(mod05b)

    mod05c = std_validator.validate_file(by_id["MOD-05c"], ValidationOptions(run_id="mod05c"))
    assert not any(r.compliance_status == ComplianceStatus.FAIL for r in mod05c.element_assessments)

    mod06a = std_validator.validate_file(by_id["MOD-06a"], ValidationOptions(run_id="mod06a"))
    assert "MISSING_TYPE_2" in _all_element_codes(mod06a)

    mod06b = std_validator.validate_file(by_id["MOD-06b"], ValidationOptions(run_id="mod06b"))
    mod06b_sd = next(r for r in mod06b.element_assessments if r.attribute_path == "00080020")
    assert mod06b_sd.compliance_status == ComplianceStatus.PASS
    assert mod06b_sd.error_codes == ()
    assert mod06b_sd.finding_detail == "Present with zero-length value (permitted for Type 2)."

    # Core: ELM-01..04d
    assert "VR_MISMATCH" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-01"], ValidationOptions(run_id="elm01"))
    )
    assert "VM_MISMATCH" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-02"], ValidationOptions(run_id="elm02"))
    )
    assert "VM_MISMATCH" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-03"], ValidationOptions(run_id="elm03"))
    )

    elm04a_std = std_validator.validate_file(by_id["ELM-04a"], ValidationOptions(run_id="e04a-s"))
    assert any(n.code == "PN_EXTENDED_CHECK_SKIPPED" for n in elm04a_std.info_notices)
    assert "PN_MISSING_FULL_NAME" not in _all_element_codes(elm04a_std)

    elm04a_strict = strict_validator.validate_file(by_id["ELM-04a"], ValidationOptions(run_id="e04a-x"))
    assert elm04a_strict.info_notices == ()
    assert {"PN_MISSING_FULL_NAME", "PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"}.issubset(
        _all_element_codes(elm04a_strict)
    )

    elm04b_strict = strict_validator.validate_file(by_id["ELM-04b"], ValidationOptions(run_id="e04b-x"))
    elm04b_codes = _all_element_codes(elm04b_strict)
    assert "PN_MISSING_FULL_NAME" not in elm04b_codes
    assert {"PN_MISSING_IDEOGRAPHIC_GROUP", "PN_MISSING_PHONETIC_GROUP"}.issubset(elm04b_codes)

    elm04c_strict = strict_validator.validate_file(by_id["ELM-04c"], ValidationOptions(run_id="e04c-x"))
    elm04c_codes = _all_element_codes(elm04c_strict)
    assert "PN_MISSING_FULL_NAME" not in elm04c_codes
    assert "PN_MISSING_IDEOGRAPHIC_GROUP" not in elm04c_codes
    assert "PN_MISSING_PHONETIC_GROUP" in elm04c_codes

    elm04d_std = std_validator.validate_file(by_id["ELM-04d"], ValidationOptions(run_id="e04d"))
    assert {"PN_TOO_MANY_GROUPS", "PN_TOO_MANY_COMPONENTS"}.issubset(_all_element_codes(elm04d_std))

    # Core: SEQ-01..03
    assert "MISSING_TYPE_1" in _all_element_codes(
        std_validator.validate_file(by_id["SEQ-01"], ValidationOptions(run_id="seq01"))
    )
    seq02_codes = _all_element_codes(std_validator.validate_file(by_id["SEQ-02"], ValidationOptions(run_id="seq02")))
    assert {"MISSING_TYPE_1", "INCOMPLETE_CODE_SEQUENCE_ITEM"}.issubset(seq02_codes)
    assert "EMPTY_TYPE_1_VALUE" in _all_element_codes(
        std_validator.validate_file(by_id["SEQ-03"], ValidationOptions(run_id="seq03"))
    )

    # Core: PIX-01..03
    pix01 = std_validator.validate_file(by_id["PIX-01"], ValidationOptions(run_id="pix01"))
    assert pix01.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.ALL_WHITE in pix01.frame_assessments[0].defect_codes

    pix02 = std_validator.validate_file(by_id["PIX-02"], ValidationOptions(run_id="pix02"))
    assert pix02.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.ALL_BLACK in pix02.frame_assessments[0].defect_codes

    pix03 = std_validator.validate_file(by_id["PIX-03"], ValidationOptions(run_id="pix03"))
    assert pix03.frame_assessments[0].decode_status == DecodeStatus.ERROR
    assert pix03.frame_assessments[0].gate_status == GateStatus.BAD
    assert DefectCode.DECODE_FAILURE in pix03.frame_assessments[0].defect_codes

    # Extended: P10-01..03
    p10_01 = std_validator.validate_file(by_id["P10-01"], ValidationOptions(run_id="p1001"))
    assert p10_01.part10.valid is False
    assert p10_01.part10.has_dicm_magic is False
    assert {"MISSING_PART10_PREAMBLE", "MISSING_FILE_META_HEADER"}.issubset({f.code for f in p10_01.part10.findings})

    p10_02 = std_validator.validate_file(by_id["P10-02"], ValidationOptions(run_id="p1002"))
    assert p10_02.part10.valid is False
    assert "MEDIA_STORAGE_SOP_INSTANCE_MISMATCH" in {f.code for f in p10_02.part10.findings}

    p10_03 = std_validator.validate_file(by_id["P10-03"], ValidationOptions(run_id="p1003"))
    assert p10_03.part10.valid is False
    assert "MISSING_REQUIRED_META_TAG" in {f.code for f in p10_03.part10.findings}

    # Extended: IOD-01..02
    iod01 = std_validator.validate_file(by_id["IOD-01"], ValidationOptions(run_id="iod01"))
    assert any(
        r.ciod_name == "UNRECOGNIZED_SOP_CLASS" and r.compliance_status == ComplianceStatus.FAIL
        for r in iod01.iod_assessments
    )

    iod02 = std_validator.validate_file(by_id["IOD-02"], ValidationOptions(run_id="iod02"))
    assert any(
        r.container_name == "Clinical Trial Subject" and r.compliance_status == ComplianceStatus.FAIL
        for r in iod02.iod_assessments
    )
    assert {"MISSING_TYPE_1", "MISSING_TYPE_2"}.issubset(_all_element_codes(iod02))

    # Extended: ELM-05..11
    elm05_codes = _all_element_codes(std_validator.validate_file(by_id["ELM-05"], ValidationOptions(run_id="elm05")))
    assert {"INVALID_VR_FORMAT", "INVALID_UID_FORMAT"}.issubset(elm05_codes)
    assert "MAX_LENGTH_EXCEEDED" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-06"], ValidationOptions(run_id="elm06"))
    )
    assert "ENUMERATED_VALUE_VIOLATION" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-07"], ValidationOptions(run_id="elm07"))
    )
    assert "VM_MISMATCH" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-08"], ValidationOptions(run_id="elm08"))
    )
    assert "PRIVATE_TAG_UNRESERVED" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-09"], ValidationOptions(run_id="elm09"))
    )
    assert "STANDARD_ELEMENT_NOT_IN_IOD" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-10"], ValidationOptions(run_id="elm10"))
    )
    assert "CHARSET_DECODE_ERROR" in _all_element_codes(
        std_validator.validate_file(by_id["ELM-11"], ValidationOptions(run_id="elm11"))
    )

    # Extended: PIX-04..09b
    assert (
        DefectCode.UNIFORM_GRAY
        in std_validator.validate_file(by_id["PIX-04"], ValidationOptions(run_id="pix04"))
        .frame_assessments[0]
        .defect_codes
    )
    pix05_ds = pydicom.dcmread(by_id["PIX-05"])
    assert int(pix05_ds.BitsStored) == 12
    assert int(pix05_ds.HighBit) == 11
    assert int(pix05_ds.pixel_array.max()) <= 4095
    assert (
        DefectCode.WHITE_NOISE
        in std_validator.validate_file(by_id["PIX-05"], ValidationOptions(run_id="pix05"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.HORIZONTAL_SYNC_ERROR
        in std_validator.validate_file(by_id["PIX-06"], ValidationOptions(run_id="pix06"))
        .frame_assessments[0]
        .defect_codes
    )
    assert (
        DefectCode.DIMENSION_MISMATCH
        in std_validator.validate_file(by_id["PIX-07"], ValidationOptions(run_id="pix07"))
        .frame_assessments[0]
        .defect_codes
    )

    pix08a_ds = pydicom.dcmread(by_id["PIX-08a"])
    assert str(pix08a_ds.PhotometricInterpretation) == "MONOCHROME1"
    assert 0x20500020 not in pix08a_ds
    assert (
        DefectCode.ALL_BLACK
        in std_validator.validate_file(by_id["PIX-08a"], ValidationOptions(run_id="pix08a"))
        .frame_assessments[0]
        .defect_codes
    )

    pix08b_ds = pydicom.dcmread(by_id["PIX-08b"])
    assert str(pix08b_ds.PhotometricInterpretation) == "MONOCHROME1"
    assert 0x20500020 not in pix08b_ds
    assert (
        DefectCode.ALL_WHITE
        in std_validator.validate_file(by_id["PIX-08b"], ValidationOptions(run_id="pix08b"))
        .frame_assessments[0]
        .defect_codes
    )

    series_edge = std_validator.validate_batch(by_id["PIX-09a"], ValidationOptions(run_id="pix09a"))
    assert series_edge.instances_evaluated == 5
    assert series_edge.quality_gate_summary.bad_count == 0
    assert series_edge.quality_gate_summary.suspect_count == 1
    assert any(
        fr.gate_status == GateStatus.SUSPECT
        and fr.defect_codes == (DefectCode.BOUNDARY_AIR_SLICE, DefectCode.ALL_BLACK)
        for res in series_edge.file_results
        for fr in res.frame_assessments
    )

    series_mid = std_validator.validate_batch(by_id["PIX-09b"], ValidationOptions(run_id="pix09b"))
    assert series_mid.instances_evaluated == 5
    assert series_mid.quality_gate_summary.bad_count == 1
    assert any(
        fr.gate_status == GateStatus.BAD and DefectCode.ALL_BLACK in fr.defect_codes
        for res in series_mid.file_results
        for fr in res.frame_assessments
    )


def test_cli_diagnostics_and_log_file_for_generated_fixtures(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    report_dir = tmp_path / "cli_out"
    generate_mr_failure_corpus(sample_dir=DEFAULT_SAMPLE_MR_DIR, output_dir=corpus_dir)

    mock_dict = _build_offline_mr_dictionary()
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        ALLOWED_INPUT_DIRS=(str(corpus_dir),),
        PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD,
    )
    validator = ComplianceValidator(dictionary_client=mock_dict, settings=settings)

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    exit_code = execute_cli_validation(
        input_file=corpus_dir / "core_10a_elm04_pn_missing_full_name.dcm",
        output_folder=report_dir,
        verbose=True,
        settings=settings,
        validator=validator,
        console=Console(file=stdout_buf, no_color=True, width=160),
        err_console=Console(file=stderr_buf, no_color=True, width=160),
    )

    assert exit_code == 0
    out_text = stdout_buf.getvalue()
    assert f"{DiagnosticSeverity.INFO.value}[PN_EXTENDED_CHECK_SKIPPED]" in out_text
    assert "SYNTHETICTEST" not in out_text

    diag_log = report_dir / "gosmart_dck_diagnostics.log"
    assert diag_log.is_file()
    log_text = diag_log.read_text(encoding="utf-8")
    assert "info[PN_EXTENDED_CHECK_SKIPPED]" in log_text
    assert "SYNTHETICTEST" not in log_text
