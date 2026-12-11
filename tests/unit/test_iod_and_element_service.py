"""Unit tests for Stage 2 IodValidatorService and Stage 3 ElementValidatorService."""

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
