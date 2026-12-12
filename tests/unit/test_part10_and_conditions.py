"""Unit tests for Stage 1 Part10ValidatorService and ConditionEvaluatorService."""

from pathlib import Path

from models.dictionary import ConditionExpr, ConditionOperator
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from gosmart_dck.model.validation import ComplianceStatus, ConditionEval, ConditionType
from gosmart_dck.service.condition_service import ConditionEvaluatorService
from gosmart_dck.service.part10_service import Part10ValidatorService
from tests.unit.test_ingest_service import build_headerless_dicom_bytes, build_synthetic_part10_bytes


def test_part10_validator_valid_file_and_readonly_path(tmp_path: Path) -> None:
    dcm_path = tmp_path / "valid_ct.dcm"
    raw_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.826.0.1.3680043.8.498.8101")
    dcm_path.write_bytes(raw_bytes)

    service = Part10ValidatorService()
    assessment, ds = service.validate(dcm_path)

    assert ds is not None
    assert assessment.valid is True
    assert assessment.has_preamble is True
    assert assessment.has_dicm_magic is True
    assert assessment.transfer_syntax_uid == str(ExplicitVRLittleEndian)
    assert assessment.findings == ()
    assert dcm_path.read_bytes() == raw_bytes


def test_part10_validator_headerless_emits_warn_and_continues() -> None:
    raw = build_headerless_dicom_bytes(sop_instance_uid="1.2.826.0.1.3680043.8.498.8102")
    assessment, ds = Part10ValidatorService().validate(raw)

    assert ds is not None
    assert assessment.valid is False
    assert assessment.has_dicm_magic is False
    codes = {f.code for f in assessment.findings}
    assert "MISSING_PART10_PREAMBLE" in codes
    assert all(f.severity == ComplianceStatus.WARN for f in assessment.findings)


def test_part10_validator_detects_uid_mismatch_and_rejects_garbage() -> None:
    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = "1.2.826.0.1.3680043.8.498.8103"
    meta = FileMetaDataset()
    meta.FileMetaInformationVersion = b"\x00\x01"
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.4"  # MR vs CT mismatch
    meta.MediaStorageSOPInstanceUID = "1.2.826.0.1.3680043.8.498.9999"
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = "1.2.826.0.1.3680043.8.498.1"
    ds.file_meta = meta

    service = Part10ValidatorService()
    assessment = service.assess_dataset(ds, has_preamble=True, has_dicm_magic=True)
    assert assessment.valid is False
    codes = {f.code for f in assessment.findings}
    assert "MEDIA_STORAGE_SOP_CLASS_MISMATCH" in codes
    assert "MEDIA_STORAGE_SOP_INSTANCE_MISMATCH" in codes

    bad_assessment, bad_ds = service.validate(b"not a dicom stream at all")
    assert bad_ds is None
    assert bad_assessment.valid is False
    assert bad_assessment.findings[0].code == "DICOM_PARSE_FAILURE"


def test_condition_evaluator_structured_operators_and_prose_fallback() -> None:
    ds = Dataset()
    ds.Modality = "CT"
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.NumberOfFrames = "1"

    evaluator = ConditionEvaluatorService()

    expr_met = ConditionExpr(
        operator=ConditionOperator.AND,
        children=(
            ConditionExpr(operator=ConditionOperator.TAG_EQUALS, tag="00080060", value="CT"),
            ConditionExpr(operator=ConditionOperator.TAG_IN, tag="(0008,0008)", values=("ORIGINAL", "DERIVED")),
            ConditionExpr(
                operator=ConditionOperator.NOT,
                children=(ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00280009"),),
            ),
        ),
    )
    assert evaluator.evaluate(ds, structured_condition=expr_met, conditional_statement=None) == (
        ConditionType.STRUCTURED,
        ConditionEval.MET,
    )

    expr_not_met = ConditionExpr(
        operator=ConditionOperator.OR,
        children=(
            ConditionExpr(operator=ConditionOperator.TAG_EQUALS, tag="00080060", value="MR"),
            ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00189073"),
        ),
    )
    assert evaluator.evaluate(ds, structured_condition=expr_not_met, conditional_statement="Fallback prose") == (
        ConditionType.STRUCTURED,
        ConditionEval.NOT_MET,
    )

    assert evaluator.evaluate(
        ds,
        structured_condition=None,
        conditional_statement="Required if contrast agent was administered.",
    ) == (ConditionType.PROSE, ConditionEval.CONDITIONAL_UNVERIFIED)

    assert evaluator.evaluate(ds, structured_condition=None, conditional_statement=None) == (
        ConditionType.NONE,
        ConditionEval.NA,
    )
