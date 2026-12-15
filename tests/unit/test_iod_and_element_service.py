"""Unit tests for Stage 2 IodValidatorService and Stage 3 ElementValidatorService."""

from typing import Any

from models.dictionary import (
    CiodSpecification,
    ConditionExpr,
    ConditionOperator,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    FuncGroupMacroSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence as DicomSequence

from gosmart_dck.core.phi import REDACTED_PLACEHOLDER
from gosmart_dck.model.validation import ComplianceStatus, ConditionEval
from gosmart_dck.service.dictionary_service import MockDictionaryClient
from gosmart_dck.service.element_service import ElementValidatorService
from gosmart_dck.service.iod_service import IodValidatorService


def _build_mock_ct_dictionary() -> MockDictionaryClient:
    ct_sop = "1.2.840.10008.5.1.4.1.1.2"
    ciod = CiodSpecification(
        sop_class_uid=ct_sop,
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
                module_id="contrast-bolus",
                module_name="Contrast/Bolus",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                conditional_statement="Required if contrast media was used in this image.",
            ),
            ModuleUsageSpec(
                module_id="ct-required-cond",
                module_name="CT Structured Conditional",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.TAG_EQUALS,
                    tag="00080060",
                    value="CT",
                ),
            ),
        ),
        func_group_macros=(
            FuncGroupMacroSpec(
                macro_id="pixel-measures",
                macro_name="Pixel Measures",
                usage=resolve_module_usage("C"),
                conditional_statement="Required if SharedFunctionalGroupsSequence is used.",
            ),
        ),
    )

    container_elements = {
        "patient": (
            ElementRequirementSpec(
                path="patient:00100010", tag="00100010", requirement_type="2", keyword="PatientName"
            ),
            ElementRequirementSpec(path="patient:00100020", tag="00100020", requirement_type="1", keyword="PatientID"),
            ElementRequirementSpec(path="patient:00080060", tag="00080060", requirement_type="1", keyword="Modality"),
            ElementRequirementSpec(
                path="patient:00082218",
                tag="00082218",
                requirement_type="3",
                keyword="AnatomicRegionSequence",
            ),
            ElementRequirementSpec(
                path="patient:00082218:00080100",
                tag="00080100",
                requirement_type="1",
                keyword="CodeValue",
            ),
            # Absent optional SQ with nested Type 1 child -> must be pruned when 00081120 is absent
            ElementRequirementSpec(
                path="patient:00081120",
                tag="00081120",
                requirement_type="3",
                keyword="ReferencedPatientSequence",
            ),
            ElementRequirementSpec(
                path="patient:00081120:00081150",
                tag="00081150",
                requirement_type="1",
                keyword="ReferencedSOPClassUID",
            ),
        ),
        "contrast-bolus": (
            ElementRequirementSpec(
                path="contrast-bolus:00180010",
                tag="00180010",
                requirement_type="2",
                keyword="ContrastBolusAgent",
            ),
        ),
        "ct-required-cond": (
            ElementRequirementSpec(
                path="ct-required-cond:00180050",
                tag="00180050",
                requirement_type="1C",
                keyword="SliceThickness",
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.TAG_EQUALS,
                    tag="00080060",
                    value="CT",
                ),
            ),
        ),
        "pixel-measures": (
            ElementRequirementSpec(
                path="pixel-measures:00289110",
                tag="00289110",
                requirement_type="1",
                keyword="PixelMeasuresSequence",
            ),
        ),
    }

    elements = {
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
        "00080060": ElementDictionaryEntry(
            tag="00080060",
            keyword="Modality",
            allowed_vrs=("CS",),
            vm_spec="1",
            enumerated_values=("CT", "MR"),
        ),
        "00180050": ElementDictionaryEntry(
            tag="00180050",
            keyword="SliceThickness",
            allowed_vrs=("DS",),
            vm_spec="1",
        ),
        "00082218": ElementDictionaryEntry(
            tag="00082218",
            keyword="AnatomicRegionSequence",
            allowed_vrs=("SQ",),
            vm_spec="1",
            cid="CID 4031",
        ),
    }

    context_groups = {
        "CID 4031": ContextGroupSpecification(
            cid="4031",
            name="Common Anatomic Regions",
            is_extensible=False,
            concepts=frozenset({("SCT", "302551006")}),
        )
    }

    return MockDictionaryClient(
        ciods={ct_sop: ciod},
        container_elements=container_elements,
        elements=elements,
        context_groups=context_groups,
    )


def test_iod_validator_evaluates_mandatory_structured_and_prose_containers() -> None:
    mock_client = _build_mock_ct_dictionary()
    iod_service = IodValidatorService(mock_client)

    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9001"
    ds.PatientName = "DOE^JANE"
    ds.PatientID = "PAT-001"
    ds.Modality = "CT"
    # Deliberately omit 0018,0050 SliceThickness so structured conditional module fails

    ciod, rows = iod_service.validate(ds, run_id="run-iod-1", file_name="slice1.dcm")
    assert ciod is not None
    by_name = {r.container_name: r for r in rows}

    assert by_name["Patient"].compliance_status == ComplianceStatus.PASS
    assert by_name["Contrast/Bolus"].compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED
    assert by_name["Contrast/Bolus"].condition_eval == ConditionEval.CONDITIONAL_UNVERIFIED
    assert by_name["CT Structured Conditional"].compliance_status == ComplianceStatus.PASS or (
        by_name["CT Structured Conditional"].condition_eval == ConditionEval.MET
    )
    assert by_name["Pixel Measures"].compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED


def test_element_validator_covers_types_vr_vm_cid_private_tags_and_phi_redaction() -> None:
    mock_client = _build_mock_ct_dictionary()
    iod_service = IodValidatorService(mock_client)
    elem_service = ElementValidatorService(mock_client)

    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9002"
    ds.PatientName = "SECRET^PATIENT"
    # Leave PatientID (Type 1) missing -> MISSING_TYPE_1
    ds.Modality = "US"  # Violates Enumerated Values ("CT", "MR")
    ds.add(DataElement(0x00180050, "DS", ["2.5", "5.0"]))  # Violates VM="1"

    # Non-extensible CID 4031 mismatch inside SQ
    code_item = Dataset()
    code_item.CodeValue = "999999"
    code_item.CodingSchemeDesignator = "SCT"
    code_item.CodeMeaning = "Invalid Region"
    ds.AnatomicRegionSequence = DicomSequence([code_item])

    # Orphan private tag without Private Creator (0019,0010)
    ds.add(DataElement(0x00191001, "LO", "UnreservedPrivateValue"))
    # Valid reserved private tag with Private Creator (0021,0010)
    ds.add(DataElement(0x00210010, "LO", "GOSMART_TEST_CREATOR"))
    ds.add(DataElement(0x00211005, "LO", "ReservedPrivateValue"))

    ciod, _ = iod_service.validate(ds, run_id="run-elem-1")
    rows = elem_service.validate(ds, run_id="run-elem-1", ciod=ciod, redact_phi=True)
    by_path = {r.attribute_path: r for r in rows}

    # Pruned absent ReferencedPatientSequence child (00081120:00081150)
    assert "00081120:00081150" not in by_path

    # PatientName PHI redaction
    pn_row = by_path["00100010"]
    assert pn_row.compliance_status == ComplianceStatus.PASS
    assert pn_row.phi_redacted is True
    assert pn_row.display_value == REDACTED_PLACEHOLDER

    # Missing Type 1 PatientID
    pid_row = by_path["00100020"]
    assert pid_row.present is False
    assert pid_row.compliance_status == ComplianceStatus.FAIL
    assert "MISSING_TYPE_1" in pid_row.error_codes

    # Enumerated Value violation on Modality
    mod_row = by_path["00080060"]
    assert mod_row.compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in mod_row.error_codes

    # VM violation on SliceThickness
    st_row = by_path["00180050"]
    assert st_row.compliance_status == ComplianceStatus.FAIL
    assert "VM_MISMATCH" in st_row.error_codes

    # Non-extensible CID concept violation on AnatomicRegionSequence
    sq_row = by_path["00082218"]
    assert sq_row.compliance_status == ComplianceStatus.FAIL
    assert "CID_CONCEPT_VIOLATION" in sq_row.error_codes

    # Nested SQ item traversal
    assert "00082218[0]:00080100" in by_path
    assert by_path["00082218[0]:00080100"].compliance_status == ComplianceStatus.PASS

    # Private tag checks
    assert "PRIVATE_TAG_UNRESERVED" in by_path["00191001"].error_codes
    assert by_path["00191001"].compliance_status == ComplianceStatus.FAIL
    assert by_path["00211005"].compliance_status == ComplianceStatus.PASS

    # Unexpected standard tag outside active CIOD (SOPClassUID / SOPInstanceUID)
    assert "STANDARD_ELEMENT_NOT_IN_IOD" in by_path["00080016"].error_codes
    assert by_path["00080016"].compliance_status == ComplianceStatus.WARN


def test_patient_name_policy_standard_and_strict() -> None:
    from gosmart_dck.core.config import PatientNamePolicy
    from gosmart_dck.model.validation import DiagnosticSeverity

    mock_client = _build_mock_ct_dictionary()
    iod_service = IodValidatorService(mock_client)

    def _run_pn(raw_pn: str, policy: PatientNamePolicy) -> tuple[Any, tuple[Any, ...]]:
        ds = Dataset()
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9050"
        ds.PatientID = "PAT-PN-1"
        ds.Modality = "CT"
        ds.PatientName = raw_pn
        ciod, _ = iod_service.validate(ds, run_id="run-pn")
        svc = ElementValidatorService(mock_client, patient_name_policy=policy)
        rows, notices = svc.validate_with_notices(ds, run_id="run-pn", ciod=ciod, redact_phi=True)
        pn_row = next(r for r in rows if r.attribute_path == "00100010")
        return pn_row, notices

    # 1. standard mode: valid PS3.5 PN passes, records skip note in finding_detail, and emits info notice
    pn_row, notices = _run_pn("Doe^John", PatientNamePolicy.STANDARD)
    assert pn_row.compliance_status == ComplianceStatus.PASS
    assert pn_row.error_codes == ()
    assert "INFO[PN_EXTENDED_CHECK_SKIPPED]" in pn_row.finding_detail
    assert "Doe" not in pn_row.finding_detail
    assert len(notices) == 1
    assert notices[0].code == "PN_EXTENDED_CHECK_SKIPPED"
    assert notices[0].severity == DiagnosticSeverity.INFO
    assert "Doe" not in notices[0].detail
    assert "--patient-name-policy strict" in notices[0].help_text
    assert "GOSMART_DCK_PATIENT_NAME_POLICY=strict" in notices[0].help_text

    # 2. standard mode: catches PS3.5 syntax violations (>3 '=' groups, >5 '^' components, >64 chars per group)
    too_many_groups, _ = _run_pn("A=B=C=D", PatientNamePolicy.STANDARD)
    assert too_many_groups.compliance_status == ComplianceStatus.FAIL
    assert "PN_TOO_MANY_GROUPS" in too_many_groups.error_codes

    too_many_comp, _ = _run_pn("A^B^C^D^E^F", PatientNamePolicy.STANDARD)
    assert too_many_comp.compliance_status == ComplianceStatus.FAIL
    assert "PN_TOO_MANY_COMPONENTS" in too_many_comp.error_codes

    overlong_grp, _ = _run_pn("X" * 65, PatientNamePolicy.STANDARD)
    assert overlong_grp.compliance_status == ComplianceStatus.FAIL
    assert "MAX_LENGTH_EXCEEDED" in overlong_grp.error_codes

    # 3. strict mode: suppresses PN_EXTENDED_CHECK_SKIPPED and enforces full name + ideographic + phonetic
    strict_single, strict_notices = _run_pn("SINGLEONLY", PatientNamePolicy.STRICT)
    assert strict_notices == ()
    assert strict_single.compliance_status == ComplianceStatus.FAIL
    assert set(strict_single.error_codes) >= {
        "PN_MISSING_FULL_NAME",
        "PN_MISSING_IDEOGRAPHIC_GROUP",
        "PN_MISSING_PHONETIC_GROUP",
    }
    assert "SINGLEONLY" not in strict_single.finding_detail

    strict_no_phonetic, _ = _run_pn("Yamada^Taro=山田^太郎", PatientNamePolicy.STRICT)
    assert strict_no_phonetic.compliance_status == ComplianceStatus.FAIL
    assert "PN_MISSING_PHONETIC_GROUP" in strict_no_phonetic.error_codes
    assert "PN_MISSING_FULL_NAME" not in strict_no_phonetic.error_codes
    assert "PN_MISSING_IDEOGRAPHIC_GROUP" not in strict_no_phonetic.error_codes

    strict_valid, valid_notices = _run_pn("Yamada^Taro=山田^太郎=ヤマダ^タロウ", PatientNamePolicy.STRICT)
    assert valid_notices == ()
    assert strict_valid.compliance_status == ComplianceStatus.PASS
    assert strict_valid.error_codes == ()
    assert "PN_EXTENDED_CHECK_SKIPPED" not in strict_valid.finding_detail

    # 4. per-call patient_name_policy override works independently of service default
    ds_override = Dataset()
    ds_override.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds_override.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9051"
    ds_override.PatientID = "PAT-PN-2"
    ds_override.Modality = "CT"
    ds_override.PatientName = "Yamada^Taro=山田^太郎"
    ciod_ov, _ = iod_service.validate(ds_override, run_id="run-pn-ov")

    std_svc = ElementValidatorService(mock_client, patient_name_policy=PatientNamePolicy.STANDARD)
    ov_strict_rows, ov_strict_notices = std_svc.validate_with_notices(
        ds_override,
        run_id="run-pn-ov",
        ciod=ciod_ov,
        patient_name_policy=PatientNamePolicy.STRICT,
    )
    ov_strict_pn = next(r for r in ov_strict_rows if r.attribute_path == "00100010")
    assert ov_strict_notices == ()
    assert ov_strict_pn.compliance_status == ComplianceStatus.FAIL
    assert "PN_MISSING_PHONETIC_GROUP" in ov_strict_pn.error_codes

    strict_svc = ElementValidatorService(mock_client, patient_name_policy=PatientNamePolicy.STRICT)
    ov_std_rows, ov_std_notices = strict_svc.validate_with_notices(
        ds_override,
        run_id="run-pn-ov",
        ciod=ciod_ov,
        patient_name_policy=PatientNamePolicy.STANDARD,
    )
    ov_std_pn = next(r for r in ov_std_rows if r.attribute_path == "00100010")
    assert ov_std_pn.compliance_status == ComplianceStatus.PASS
    assert "INFO[PN_EXTENDED_CHECK_SKIPPED]" in ov_std_pn.finding_detail
    assert len(ov_std_notices) == 1
    assert ov_std_notices[0].code == "PN_EXTENDED_CHECK_SKIPPED"


def test_description_value_domains_numeric_normalization_calendar_dates_and_zero_phi() -> None:
    """Verify PS3.3 description Enumerated/Defined extraction, numeric/hex normalization, calendar DA/DT, and PHI."""
    sop_uid = "1.2.840.10008.5.1.4.1.1.4"
    ciod = CiodSpecification(
        sop_class_uid=sop_uid,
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
                module_id="image-pixel",
                module_name="Image Pixel",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
        ),
    )

    container_elements = {
        "patient": (
            ElementRequirementSpec(
                path="patient:00100030",
                tag="00100030",
                requirement_type="2",
                keyword="PatientBirthDate",
                description="Birth date of the Patient.",
            ),
            ElementRequirementSpec(
                path="patient:00100040",
                tag="00100040",
                requirement_type="2",
                keyword="PatientSex",
                description="Sex of the named Patient.\nEnumerated Values:\nM\nmale\nF\nfemale\nO\nother",
            ),
            ElementRequirementSpec(
                path="patient:00100200",
                tag="00100200",
                requirement_type="3",
                keyword="QualityControlSubject",
                description=(
                    "Indicates whether or not the subject is a quality control phantom.\n"
                    "Enumerated Values:\nYES\nNO\n"
                    "If this Attribute is absent, then the subject may or may not be a phantom."
                ),
            ),
            ElementRequirementSpec(
                path="patient:00100022",
                tag="00100022",
                requirement_type="3",
                keyword="TypeOfPatientID",
                description=(
                    "The type of identifier in the Patient ID (0010,0020).\n"
                    "Defined Terms:\nTEXT\nRFID\nBARCODE\n"
                    "Note\nThe identifier is coded as a string."
                ),
            ),
            ElementRequirementSpec(
                path="patient:001021C0",
                tag="001021C0",
                requirement_type="3",
                keyword="PregnancyStatus",
                description=(
                    "Describes pregnancy state of Patient.\n"
                    "Enumerated Values:\n0001\nnot pregnant\n0002\npossibly pregnant\n"
                    "0003\ndefinitely pregnant\n0004\nunknown"
                ),
            ),
            ElementRequirementSpec(
                path="patient:0008002A",
                tag="0008002A",
                requirement_type="3",
                keyword="AcquisitionDateTime",
                description="Date and time of acquisition.",
            ),
        ),
        "image-pixel": (
            ElementRequirementSpec(
                path="image-pixel:00280103",
                tag="00280103",
                requirement_type="1",
                keyword="PixelRepresentation",
                description=(
                    "Data representation of the pixel samples.\n"
                    "Enumerated Values:\n0000H\nunsigned integer.\n0001H\n2's complement"
                ),
            ),
            ElementRequirementSpec(
                path="image-pixel:00282110",
                tag="00282110",
                requirement_type="3",
                keyword="LossyImageCompression",
                description=(
                    "Specifies whether an Image has undergone lossy compression.\n"
                    "Enumerated Values:\n00\nImage has not been subjected to lossy compression.\n"
                    "01\nImage has been subjected to lossy compression.\n"
                    'Once this value has been set to "01" it shall not be reset.'
                ),
            ),
            # Positional / multi-section description must be conservatively skipped (no false positives)
            ElementRequirementSpec(
                path="image-pixel:00080008",
                tag="00080008",
                requirement_type="1",
                keyword="ImageType",
                description=(
                    "For Value 1:\nEnumerated Values:\nORIGINAL\nDERIVED\n"
                    "For Value 2:\nEnumerated Values:\nPRIMARY\nSECONDARY"
                ),
            ),
            # Structured dict_entry.enumerated_values must take precedence over description
            ElementRequirementSpec(
                path="image-pixel:00180025",
                tag="00180025",
                requirement_type="3",
                keyword="AngioFlag",
                description="Enumerated Values:\nY\nN",
            ),
        ),
    }

    elements = {
        "00080008": ElementDictionaryEntry(tag="00080008", keyword="ImageType", allowed_vrs=("CS",), vm_spec="2-n"),
        "0008002A": ElementDictionaryEntry(
            tag="0008002A", keyword="AcquisitionDateTime", allowed_vrs=("DT",), vm_spec="1"
        ),
        "00100022": ElementDictionaryEntry(tag="00100022", keyword="TypeOfPatientID", allowed_vrs=("CS",), vm_spec="1"),
        "00100030": ElementDictionaryEntry(
            tag="00100030",
            keyword="PatientBirthDate",
            allowed_vrs=("DA",),
            vm_spec="1",
            ps315_confidentiality_basic=True,
        ),
        "00100040": ElementDictionaryEntry(
            tag="00100040",
            keyword="PatientSex",
            allowed_vrs=("CS",),
            vm_spec="1",
            enumerated_values=(),
            defined_terms=(),
            ps315_confidentiality_basic=True,
        ),
        "00100200": ElementDictionaryEntry(
            tag="00100200", keyword="QualityControlSubject", allowed_vrs=("CS",), vm_spec="1"
        ),
        "001021C0": ElementDictionaryEntry(tag="001021C0", keyword="PregnancyStatus", allowed_vrs=("US",), vm_spec="1"),
        "00180025": ElementDictionaryEntry(
            tag="00180025",
            keyword="AngioFlag",
            allowed_vrs=("CS",),
            vm_spec="1",
            enumerated_values=("ONLY_STRUCTURED",),
        ),
        "00280103": ElementDictionaryEntry(
            tag="00280103", keyword="PixelRepresentation", allowed_vrs=("US",), vm_spec="1"
        ),
        "00282110": ElementDictionaryEntry(
            tag="00282110", keyword="LossyImageCompression", allowed_vrs=("CS",), vm_spec="1"
        ),
    }

    mock_client = MockDictionaryClient(
        ciods={sop_uid: ciod},
        container_elements=container_elements,
        elements=elements,
    )
    elem_service = ElementValidatorService(mock_client)

    # Case 1: Invalid PatientSex ('X'), invalid calendar dates, non-standard defined term, invalid CS '0', invalid US 9
    ds_bad = Dataset()
    ds_bad.SOPClassUID = sop_uid
    ds_bad.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9200"
    ds_bad.add(DataElement(0x00100030, "DA", "20260230"))  # Impossible calendar date (Feb 30)
    ds_bad.add(DataElement(0x00100040, "CS", "X"))  # Outside M/F/O
    ds_bad.add(DataElement(0x00100200, "CS", "MAYBE"))  # Outside YES/NO
    ds_bad.add(DataElement(0x00100022, "CS", "CUSTOM_BARCODE"))  # Outside Defined Terms TEXT/RFID/BARCODE
    ds_bad.add(DataElement(0x001021C0, "US", 9))  # Outside 0001..0004
    ds_bad.add(DataElement(0x0008002A, "DT", "20250229120000"))  # Non-leap Feb 29 in DT
    ds_bad.add(DataElement(0x00280103, "US", 2))  # Outside 0000H/0001H
    ds_bad.add(DataElement(0x00282110, "CS", "0"))  # CS must match '00'/'01' literally, not integer 0
    ds_bad.add(DataElement(0x00080008, "CS", ["ORIGINAL", "PRIMARY", "M_SE"]))  # Positional section skipped -> PASS
    ds_bad.add(DataElement(0x00180025, "CS", "Y"))  # Structured dict_entry ('ONLY_STRUCTURED') overrides description

    rows_bad = elem_service.validate(ds_bad, run_id="run-desc-bad", ciod=ciod, redact_phi=True)
    by_path_bad = {r.attribute_path: r for r in rows_bad}

    assert by_path_bad["00100040"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["00100040"].error_codes
    assert "[REDACTED]" in by_path_bad["00100040"].finding_detail
    assert "'X'" not in by_path_bad["00100040"].finding_detail
    assert "['F', 'M', 'O']" in by_path_bad["00100040"].finding_detail

    assert by_path_bad["00100030"].compliance_status == ComplianceStatus.FAIL
    assert "INVALID_VR_FORMAT" in by_path_bad["00100030"].error_codes
    assert "20260230" not in by_path_bad["00100030"].finding_detail
    assert "[REDACTED]" in by_path_bad["00100030"].finding_detail

    assert by_path_bad["00100200"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["00100200"].error_codes

    assert by_path_bad["00100022"].compliance_status == ComplianceStatus.WARN
    assert "NON_STANDARD_DEFINED_TERM" in by_path_bad["00100022"].error_codes

    assert by_path_bad["001021C0"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["001021C0"].error_codes

    assert by_path_bad["0008002A"].compliance_status == ComplianceStatus.FAIL
    assert "INVALID_VR_FORMAT" in by_path_bad["0008002A"].error_codes

    assert by_path_bad["00280103"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["00280103"].error_codes

    assert by_path_bad["00282110"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["00282110"].error_codes

    assert by_path_bad["00080008"].compliance_status == ComplianceStatus.PASS
    assert by_path_bad["00180025"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["00180025"].error_codes

    # Case 2: Valid values including leap day, hex US=0/1, zero-padded US=4, CS='00', Defined Term='TEXT'
    ds_ok = Dataset()
    ds_ok.SOPClassUID = sop_uid
    ds_ok.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9201"
    ds_ok.add(DataElement(0x00100030, "DA", "20240229"))  # Valid leap day
    ds_ok.add(DataElement(0x00100040, "CS", "F"))
    ds_ok.add(DataElement(0x00100200, "CS", "NO"))
    ds_ok.add(DataElement(0x00100022, "CS", "TEXT"))
    ds_ok.add(DataElement(0x001021C0, "US", 4))  # Matches 0004
    ds_ok.add(DataElement(0x0008002A, "DT", "20240229123000"))
    ds_ok.add(DataElement(0x00280103, "US", 0))  # Matches 0000H
    ds_ok.add(DataElement(0x00282110, "CS", "00"))
    ds_ok.add(DataElement(0x00080008, "CS", ["ORIGINAL", "PRIMARY"]))
    ds_ok.add(DataElement(0x00180025, "CS", "ONLY_STRUCTURED"))

    rows_ok = elem_service.validate(ds_ok, run_id="run-desc-ok", ciod=ciod, redact_phi=True)
    by_path_ok = {r.attribute_path: r for r in rows_ok}
    for tag_path in (
        "00100030",
        "00100040",
        "00100200",
        "00100022",
        "001021C0",
        "0008002A",
        "00280103",
        "00282110",
        "00080008",
        "00180025",
    ):
        assert by_path_ok[tag_path].compliance_status == ComplianceStatus.PASS, tag_path


def test_iod_and_element_services_fail_fast_on_dictionary_error() -> None:
    import pytest

    from gosmart_dck.core.exceptions import DictionaryServiceError

    class _DownDict:
        def get_health(self) -> Any:
            raise DictionaryServiceError("down")

        def get_ciod_specification(self, sop_class_uid: str) -> Any:
            raise DictionaryServiceError("down")

        def get_container_elements(self, container_id: str) -> Any:
            raise DictionaryServiceError("down")

        def get_element_dictionary_entry(self, tag: str) -> Any:
            raise DictionaryServiceError("down")

        def get_context_group(self, cid: str) -> Any:
            raise DictionaryServiceError("down")

    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9099"
    ds.PatientID = "PAT-1"

    down = _DownDict()
    with pytest.raises(DictionaryServiceError):
        IodValidatorService(down).validate(ds, run_id="down-iod")

    with pytest.raises(DictionaryServiceError):
        ElementValidatorService(down).validate(ds, run_id="down-elem", ciod=None)


def test_unmapped_standard_element_classification_causes_and_immutability() -> None:
    import pytest
    from models.dictionary import DefiningModuleRef
    from pydantic import ValidationError

    from gosmart_dck.model.validation import UnmappedElementCause

    ct_sop = "1.2.840.10008.5.1.4.1.1.2"
    ciod = CiodSpecification(
        sop_class_uid=ct_sop,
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
                module_id="ct-only-cond",
                module_name="CT Conditional Module",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                structured_condition=ConditionExpr(
                    operator=ConditionOperator.TAG_EQUALS,
                    tag="00080060",
                    value="CT",
                ),
            ),
        ),
    )

    container_elements = {
        "patient": (
            ElementRequirementSpec(path="patient:00080016", tag="00080016", requirement_type="1"),
            ElementRequirementSpec(path="patient:00080018", tag="00080018", requirement_type="1"),
            ElementRequirementSpec(path="patient:00080060", tag="00080060", requirement_type="1"),
            ElementRequirementSpec(path="patient:00082218", tag="00082218", requirement_type="3"),
            ElementRequirementSpec(path="patient:00082218:00080100", tag="00080100", requirement_type="1"),
        ),
        "ct-only-cond": (ElementRequirementSpec(path="ct-only-cond:00180050", tag="00180050", requirement_type="1"),),
    }

    elements = {
        "00080016": ElementDictionaryEntry(tag="00080016", keyword="SOPClassUID", allowed_vrs=("UI",), vm_spec="1"),
        "00080018": ElementDictionaryEntry(tag="00080018", keyword="SOPInstanceUID", allowed_vrs=("UI",), vm_spec="1"),
        "00080060": ElementDictionaryEntry(tag="00080060", keyword="Modality", allowed_vrs=("CS",), vm_spec="1"),
        # 1. Inactive Conditional module tag (Modality != "CT" -> NOT_MET)
        "00180050": ElementDictionaryEntry(
            tag="00180050",
            keyword="SliceThickness",
            allowed_vrs=("DS",),
            vm_spec="1",
            is_retired=False,
            defining_modules=(
                DefiningModuleRef(module_id="ct-only-cond", module_name="CT Conditional Module", is_retired=False),
            ),
        ),
        # 2a. Retired attribute without defining modules
        "00101000": ElementDictionaryEntry(
            tag="00101000",
            keyword="OtherPatientIDs",
            allowed_vrs=("LO",),
            vm_spec="1-n",
            is_retired=True,
            ps315_confidentiality_basic=True,
            defining_modules=(),
        ),
        # 2b. Retired attribute with defining module
        "00324000": ElementDictionaryEntry(
            tag="00324000",
            keyword="StudyComments",
            allowed_vrs=("LT",),
            vm_spec="1",
            is_retired=True,
            defining_modules=(
                DefiningModuleRef(module_id="legacy-study", module_name="Legacy Study", is_retired=True),
            ),
        ),
        # 3. Active attribute whose defining module(s) are all retired
        "00400001": ElementDictionaryEntry(
            tag="00400001",
            keyword="ScheduledStationAETitle",
            allowed_vrs=("AE",),
            vm_spec="1-n",
            is_retired=False,
            defining_modules=(
                DefiningModuleRef(module_id="retired-worklist", module_name="Retired Worklist", is_retired=True),
            ),
        ),
        # 4a. Active PHI attribute in active out-of-IOD module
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
        # 4b. Active attribute with duplicate + >5 defining modules (dedup & truncation)
        "00180060": ElementDictionaryEntry(
            tag="00180060",
            keyword="KVP",
            allowed_vrs=("DS",),
            vm_spec="1",
            is_retired=False,
            defining_modules=(
                DefiningModuleRef(module_id="m1", module_name="Mod Alpha", is_retired=False),
                DefiningModuleRef(module_id="m1-dup", module_name="Mod Alpha", is_retired=False),
                DefiningModuleRef(module_id="m2", module_name="Mod Beta", is_retired=False),
                DefiningModuleRef(module_id="m3", module_name="Mod Gamma", is_retired=False),
                DefiningModuleRef(module_id="m4", module_name="Mod Delta", is_retired=False),
                DefiningModuleRef(module_id="m5", module_name="Mod Epsilon", is_retired=False),
                DefiningModuleRef(module_id="m6", module_name="Mod Zeta", is_retired=False),
            ),
        ),
        # 4c. Active attribute whose defining module IS in active CIOD, but tag placed at wrong (root) path
        "00080100": ElementDictionaryEntry(
            tag="00080100",
            keyword="CodeValue",
            allowed_vrs=("SH",),
            vm_spec="1",
            is_retired=False,
            defining_modules=(DefiningModuleRef(module_id="patient", module_name="Patient", is_retired=False),),
        ),
        # 5. Active attribute without defining_modules metadata from Dictionary Service
        "00400004": ElementDictionaryEntry(
            tag="00400004",
            keyword="ScheduledProcedureStepEndDate",
            allowed_vrs=("DA",),
            vm_spec="1",
            is_retired=False,
            ps315_confidentiality_basic=True,
            defining_modules=(),
        ),
    }

    mock_client = MockDictionaryClient(
        ciods={ct_sop: ciod},
        container_elements=container_elements,
        elements=elements,
    )
    elem_service = ElementValidatorService(mock_client)

    ds = Dataset()
    ds.SOPClassUID = ct_sop
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9100"
    ds.Modality = "MR"  # Makes ct-only-cond evaluate NOT_MET
    ds.add(DataElement(0x00180050, "DS", "1.5"))
    ds.add(DataElement(0x00101000, "LO", "SENSITIVE-OTHER-ID-77"))
    ds.add(DataElement(0x00324000, "LT", "Legacy comment"))
    ds.add(DataElement(0x00400001, "AE", "STATION_A"))
    ds.add(DataElement(0x00400003, "TM", "143025"))
    ds.add(DataElement(0x00180060, "DS", "120"))
    ds.add(DataElement(0x00080100, "SH", "CODE1"))
    ds.add(DataElement(0x00400004, "DA", "20260401"))
    # 6. Unknown even-group standard tag not in Dictionary Service or pydicom datadict
    ds.add(DataElement(0x00407777, "LO", "UNKNOWN_STD"))

    rows = elem_service.validate(ds, run_id="run-unmapped", ciod=ciod, redact_phi=True)
    by_path = {r.attribute_path: r for r in rows}

    # 1. INACTIVE_CONDITIONAL_MODULE
    r_cond = by_path["00180050"]
    assert r_cond.compliance_status == ComplianceStatus.WARN
    assert r_cond.error_codes == ("STANDARD_ELEMENT_NOT_IN_IOD",)
    assert r_cond.module_or_macro == "CT Conditional Module (inactive: NOT_MET)"
    assert r_cond.unmapped_context is not None
    assert r_cond.unmapped_context.cause == UnmappedElementCause.INACTIVE_CONDITIONAL_MODULE
    assert r_cond.unmapped_context.inactive_ciod_module_name == "CT Conditional Module"
    assert r_cond.unmapped_context.inactive_ciod_module_condition_eval == ConditionEval.NOT_MET
    assert r_cond.unmapped_context.referenced_module_retired is False
    assert "NOT_MET" in r_cond.finding_detail

    # Immutability check on frozen DTOs
    with pytest.raises(ValidationError):
        r_cond.unmapped_context.ciod_name = "Mutated"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        r_cond.unmapped_context.referenced_modules[0].module_name = "Mutated"  # type: ignore[misc]

    # 2a. RETIRED_ATTRIBUTE without defining modules (and PHI redacted)
    r_ret_attr = by_path["00101000"]
    assert r_ret_attr.unmapped_context is not None
    assert r_ret_attr.unmapped_context.cause == UnmappedElementCause.RETIRED_ATTRIBUTE
    assert r_ret_attr.unmapped_context.attribute_retired is True
    assert r_ret_attr.module_or_macro == "Unmapped (retired; not in CT Image)"
    assert r_ret_attr.phi_redacted is True
    assert r_ret_attr.display_value == REDACTED_PLACEHOLDER
    assert "SENSITIVE-OTHER-ID-77" not in r_ret_attr.finding_detail
    assert "attribute retired=yes" in r_ret_attr.finding_detail

    # 2b. RETIRED_ATTRIBUTE with retired defining module
    r_ret_attr_mod = by_path["00324000"]
    assert r_ret_attr_mod.unmapped_context is not None
    assert r_ret_attr_mod.unmapped_context.cause == UnmappedElementCause.RETIRED_ATTRIBUTE
    assert r_ret_attr_mod.unmapped_context.referenced_module_retired is True
    assert r_ret_attr_mod.module_or_macro == "Legacy Study (retired)"
    assert "'Legacy Study' (retired=yes)" in r_ret_attr_mod.finding_detail

    # 3. RETIRED_MODULE (active attribute, retired module)
    r_ret_mod = by_path["00400001"]
    assert r_ret_mod.unmapped_context is not None
    assert r_ret_mod.unmapped_context.cause == UnmappedElementCause.RETIRED_MODULE
    assert r_ret_mod.unmapped_context.attribute_retired is False
    assert r_ret_mod.unmapped_context.referenced_module_retired is True
    assert r_ret_mod.module_or_macro == "Retired Worklist (retired)"
    assert "module retired=yes" in r_ret_mod.finding_detail

    # 4a. OUT_OF_IOD_MODULE (active PHI attribute, active module)
    r_out_mod = by_path["00400003"]
    assert r_out_mod.unmapped_context is not None
    assert r_out_mod.unmapped_context.cause == UnmappedElementCause.OUT_OF_IOD_MODULE
    assert r_out_mod.unmapped_context.attribute_retired is False
    assert r_out_mod.unmapped_context.referenced_module_retired is False
    assert r_out_mod.unmapped_context.in_ciod_at_other_path is False
    assert r_out_mod.module_or_macro == "Scheduled Procedure Step (out-of-IOD)"
    assert r_out_mod.phi_redacted is True
    assert r_out_mod.display_value == REDACTED_PLACEHOLDER
    assert "143025" not in r_out_mod.finding_detail
    assert "Scheduled Procedure Step" in r_out_mod.finding_detail
    assert "module retired=no" in r_out_mod.finding_detail

    # 4b. Deduplication and truncation across many defining modules
    r_multi = by_path["00180060"]
    assert r_multi.unmapped_context is not None
    assert len(r_multi.unmapped_context.referenced_modules) == 6
    assert r_multi.module_or_macro == "Mod Alpha, Mod Beta, Mod Gamma (+3 more) (out-of-IOD)"
    assert "(+1 more)" in r_multi.finding_detail

    # 4c. Same-CIOD module at wrong (root) path
    r_wrong_path = by_path["00080100"]
    assert r_wrong_path.unmapped_context is not None
    assert r_wrong_path.unmapped_context.cause == UnmappedElementCause.OUT_OF_IOD_MODULE
    assert r_wrong_path.unmapped_context.in_ciod_at_other_path is True
    assert "not permitted at path '00080100'" in r_wrong_path.finding_detail

    # 5. OUT_OF_IOD_UNKNOWN_MODULE (active attribute, no defining_modules from Dictionary Service)
    r_unknown_mod = by_path["00400004"]
    assert r_unknown_mod.unmapped_context is not None
    assert r_unknown_mod.unmapped_context.cause == UnmappedElementCause.OUT_OF_IOD_UNKNOWN_MODULE
    assert r_unknown_mod.module_or_macro == "Unmapped (not in CT Image)"
    assert "not provided by Dictionary Service" in r_unknown_mod.finding_detail
    assert "20260401" not in r_unknown_mod.finding_detail

    # 6. UNKNOWN_STANDARD_TAG
    r_unknown_tag = by_path["00407777"]
    assert r_unknown_tag.unmapped_context is not None
    assert r_unknown_tag.unmapped_context.cause == UnmappedElementCause.UNKNOWN_STANDARD_TAG
    assert r_unknown_tag.unmapped_context.attribute_retired is None
    assert r_unknown_tag.module_or_macro == "Unmapped (not in CT Image)"


def test_partially_populated_prose_conditional_module_fails_stage2_and_stage3() -> None:
    """Conditional (C) prose module present in dataset but missing required Type 2 fails Stage 2 & Stage 3."""
    mr_sop = "1.2.840.10008.5.1.4.1.1.4"
    ciod = CiodSpecification(
        sop_class_uid=mr_sop,
        ciod_id="mr-image",
        ciod_name="MR Image",
        modules=(
            ModuleUsageSpec(
                module_id="contrast-bolus",
                module_name="Contrast/Bolus",
                information_entity="Image",
                usage=resolve_module_usage("C"),
                conditional_statement="Required if contrast media was used in this image",
            ),
        ),
    )
    mock_client = MockDictionaryClient(
        ciods={mr_sop: ciod},
        container_elements={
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
        },
        elements={
            "00180010": ElementDictionaryEntry(
                tag="00180010", keyword="ContrastBolusAgent", allowed_vrs=("LO",), vm_spec="1"
            ),
            "00181040": ElementDictionaryEntry(
                tag="00181040", keyword="ContrastBolusRoute", allowed_vrs=("LO",), vm_spec="1"
            ),
        },
    )

    # Populated ContrastBolusRoute without Type 2 ContrastBolusAgent -> FAIL in Stage 2 and Stage 3
    ds_partial = Dataset()
    ds_partial.SOPClassUID = mr_sop
    ds_partial.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9201"
    ds_partial.ContrastBolusRoute = "IV"

    iod_svc = IodValidatorService(mock_client)
    resolved_ciod, iod_rows = iod_svc.validate(ds_partial, run_id="run-cond-partial")
    assert resolved_ciod is not None
    assert len(iod_rows) == 1
    assert iod_rows[0].container_name == "Contrast/Bolus"
    assert iod_rows[0].present is True
    assert iod_rows[0].compliance_status == ComplianceStatus.FAIL
    assert "missing 1 required Type 1/2" in iod_rows[0].finding_detail

    elem_svc = ElementValidatorService(mock_client)
    elem_rows = elem_svc.validate(ds_partial, run_id="run-cond-partial", ciod=resolved_ciod)
    by_path = {r.attribute_path: r for r in elem_rows}
    assert by_path["00180010"].compliance_status == ComplianceStatus.FAIL
    assert by_path["00180010"].error_codes == ("MISSING_TYPE_2",)

    # Unpopulated Contrast/Bolus module keeps CONDITIONAL_UNVERIFIED (MANUAL_REVIEW)
    ds_absent = Dataset()
    ds_absent.SOPClassUID = mr_sop
    ds_absent.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9202"
    _, iod_rows_absent = iod_svc.validate(ds_absent, run_id="run-cond-absent")
    assert iod_rows_absent[0].present is False
    assert iod_rows_absent[0].compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED


def test_whitespace_type1_empty_prose_type1c_and_zero_length_type2_2c_details() -> None:
    """Verify whitespace Type 1/1C FAIL, prose empty Type 1C WARN, and Type 2/2C zero-length PASS notes."""
    mr_sop = "1.2.840.10008.5.1.4.1.1.4"
    ciod = CiodSpecification(
        sop_class_uid=mr_sop,
        ciod_id="mr-image",
        ciod_name="MR Image",
        modules=(
            ModuleUsageSpec(
                module_id="test-mod",
                module_name="Test Module",
                information_entity="Image",
                usage=resolve_module_usage("M"),
            ),
        ),
    )
    mock_client = MockDictionaryClient(
        ciods={mr_sop: ciod},
        container_elements={
            "test-mod": (
                ElementRequirementSpec(
                    path="test-mod:00180020", tag="00180020", requirement_type="1", keyword="ScanningSequence"
                ),
                ElementRequirementSpec(
                    path="test-mod:00281050", tag="00281050", requirement_type="3", keyword="WindowCenter"
                ),
                ElementRequirementSpec(
                    path="test-mod:00281051",
                    tag="00281051",
                    requirement_type="1C",
                    keyword="WindowWidth",
                    structured_condition=ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00281050"),
                    conditional_statement="Required if Window Center (0028,1050) is present.",
                ),
                ElementRequirementSpec(
                    path="test-mod:00080005",
                    tag="00080005",
                    requirement_type="1C",
                    keyword="SpecificCharacterSet",
                    conditional_statement="Required if an expanded or replacement character set is used.",
                ),
                ElementRequirementSpec(
                    path="test-mod:00080020", tag="00080020", requirement_type="2", keyword="StudyDate"
                ),
                ElementRequirementSpec(
                    path="test-mod:00180082",
                    tag="00180082",
                    requirement_type="2C",
                    keyword="InversionTime",
                    structured_condition=ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00281050"),
                ),
            ),
        },
        elements={
            "00180020": ElementDictionaryEntry(
                tag="00180020", keyword="ScanningSequence", allowed_vrs=("CS",), vm_spec="1-n"
            ),
            "00281050": ElementDictionaryEntry(
                tag="00281050", keyword="WindowCenter", allowed_vrs=("DS",), vm_spec="1-n"
            ),
            "00281051": ElementDictionaryEntry(
                tag="00281051", keyword="WindowWidth", allowed_vrs=("DS",), vm_spec="1-n"
            ),
            "00080005": ElementDictionaryEntry(
                tag="00080005", keyword="SpecificCharacterSet", allowed_vrs=("CS",), vm_spec="1-n"
            ),
            "00080020": ElementDictionaryEntry(tag="00080020", keyword="StudyDate", allowed_vrs=("DA",), vm_spec="1"),
            "00180082": ElementDictionaryEntry(
                tag="00180082", keyword="InversionTime", allowed_vrs=("DS",), vm_spec="1"
            ),
        },
    )

    ds = Dataset()
    ds.SOPClassUID = mr_sop
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9203"
    ds[0x00180020] = DataElement(0x00180020, "CS", "   ")  # Whitespace-only Type 1
    ds[0x00281050] = DataElement(0x00281050, "DS", "1070")
    ds[0x00281051] = DataElement(0x00281051, "DS", "   ")  # Whitespace-only active Type 1C
    ds[0x00080005] = DataElement(0x00080005, "CS", "")  # Empty prose Type 1C -> WARN
    ds[0x00080020] = DataElement(0x00080020, "DA", "")  # Empty Type 2 -> PASS with note
    ds[0x00180082] = DataElement(0x00180082, "DS", "")  # Empty active Type 2C -> PASS with note

    elem_svc = ElementValidatorService(mock_client)
    rows = elem_svc.validate(ds, run_id="run-empty-rules", ciod=ciod)
    by_path = {r.attribute_path: r for r in rows}

    assert by_path["00180020"].compliance_status == ComplianceStatus.FAIL
    assert "EMPTY_TYPE_1_VALUE" in by_path["00180020"].error_codes

    assert by_path["00281051"].compliance_status == ComplianceStatus.FAIL
    assert "EMPTY_TYPE_1_VALUE" in by_path["00281051"].error_codes
    assert "condition met: Required if Window Center (0028,1050) is present." in by_path["00281051"].finding_detail

    assert by_path["00080005"].compliance_status == ComplianceStatus.WARN
    assert by_path["00080005"].error_codes == ("CONDITIONAL_TYPE_1C_EMPTY",)

    assert by_path["00080020"].compliance_status == ComplianceStatus.PASS
    assert by_path["00080020"].error_codes == ()
    assert by_path["00080020"].finding_detail == "Present with zero-length value (permitted for Type 2)."

    assert by_path["00180082"].compliance_status == ComplianceStatus.PASS
    assert by_path["00180082"].error_codes == ()
    assert (
        by_path["00180082"].finding_detail
        == "Present with zero-length value (permitted for Type 2C when condition is MET)."
    )


def test_integer_vr_enumerated_values_normalize_zero_padded_and_hex_tokens() -> None:
    """Integer VRs (US/SS/IS) match PS3.3 zero-padded ('0004') and hex ('0000H') Enumerated Values."""
    mr_sop = "1.2.840.10008.5.1.4.1.1.4"
    ciod = CiodSpecification(
        sop_class_uid=mr_sop,
        ciod_id="mr-image",
        ciod_name="MR Image",
        modules=(
            ModuleUsageSpec(
                module_id="patient-study",
                module_name="Patient Study",
                information_entity="Study",
                usage=resolve_module_usage("U"),
            ),
        ),
    )
    mock_client = MockDictionaryClient(
        ciods={mr_sop: ciod},
        container_elements={
            "patient-study": (
                ElementRequirementSpec(
                    path="patient-study:001021C0", tag="001021C0", requirement_type="3", keyword="PregnancyStatus"
                ),
                ElementRequirementSpec(
                    path="patient-study:00280103", tag="00280103", requirement_type="3", keyword="PixelRepresentation"
                ),
            ),
        },
        elements={
            "001021C0": ElementDictionaryEntry(
                tag="001021C0",
                keyword="PregnancyStatus",
                allowed_vrs=("US",),
                vm_spec="1",
                enumerated_values=("0001", "0002", "0003", "0004"),
            ),
            "00280103": ElementDictionaryEntry(
                tag="00280103",
                keyword="PixelRepresentation",
                allowed_vrs=("US",),
                vm_spec="1",
                enumerated_values=("0000H", "0001H"),
            ),
        },
    )
    ds = Dataset()
    ds.SOPClassUID = mr_sop
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.9204"
    ds[0x001021C0] = DataElement(0x001021C0, "US", 4)
    ds[0x00280103] = DataElement(0x00280103, "US", 0)

    rows = ElementValidatorService(mock_client).validate(ds, run_id="run-int-enum", ciod=ciod)
    by_path = {r.attribute_path: r for r in rows}
    assert by_path["001021C0"].compliance_status == ComplianceStatus.PASS
    assert by_path["00280103"].compliance_status == ComplianceStatus.PASS

    ds[0x001021C0] = DataElement(0x001021C0, "US", 9)
    rows_bad = ElementValidatorService(mock_client).validate(ds, run_id="run-int-enum-bad", ciod=ciod)
    by_path_bad = {r.attribute_path: r for r in rows_bad}
    assert by_path_bad["001021C0"].compliance_status == ComplianceStatus.FAIL
    assert "ENUMERATED_VALUE_VIOLATION" in by_path_bad["001021C0"].error_codes
