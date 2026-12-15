"""Unit tests for CsvReportWriterService, TtlReportStoreService, ComplianceValidator, and BatchJobService."""

import csv
import io
import os
import time
from pathlib import Path

import numpy as np
import pydicom
import pytest
from models.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    DictionaryServiceStatus,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from gosmart_dck.core.config import Settings
from gosmart_dck.core.exceptions import DictionaryServiceError, ReportNotFoundError
from gosmart_dck.model.job import JobStatus
from gosmart_dck.model.pixel import DefectCode, GateStatus
from gosmart_dck.model.validation import ValidationOptions
from gosmart_dck.service.batch_job_service import BatchJobService
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.dictionary_service import MockDictionaryClient
from gosmart_dck.service.report_service import (
    ELEMENT_CSV_COLUMNS,
    IOD_CSV_COLUMNS,
    PIXEL_CSV_COLUMNS,
    CsvReportWriterService,
    TtlReportStoreService,
)


class _OutageDictionaryClient:
    """Simulates a completely unreachable GoSmart Dictionary Service."""

    def get_health(self) -> DictionaryServiceStatus:
        raise DictionaryServiceError("connection refused")

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        raise DictionaryServiceError("connection refused")

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        raise DictionaryServiceError("connection refused")

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        raise DictionaryServiceError("connection refused")

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        raise DictionaryServiceError("connection refused")


def _build_ct_slice_bytes(
    *,
    sop_instance_uid: str,
    series_uid: str = "1.2.840.113619.2.55.3.99",
    instance_number: int = 1,
    is_air_rail: bool = False,
) -> bytes:
    meta = FileMetaDataset()
    meta.FileMetaInformationVersion = b"\x00\x01"
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    meta.MediaStorageSOPInstanceUID = sop_instance_uid
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = "1.2.826.0.1.3680043.8.498.1"

    ds = FileDataset(io.BytesIO(), {}, file_meta=meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = sop_instance_uid
    ds.SeriesInstanceUID = series_uid
    ds.StudyInstanceUID = "1.2.840.113619.2.55.1.99"
    ds.Modality = "CT"
    ds.PatientName = "Doe^Jane"
    ds.PatientID = "PAT-777"
    ds.InstanceNumber = str(instance_number)
    ds.Rows = 64
    ds.Columns = 64
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1

    if is_air_rail:
        arr = np.full((64, 64), -1024, dtype=np.int16)
    else:
        yy, xx = np.mgrid[0:64, 0:64]
        arr = ((yy * 12 + xx * 9) - 500).astype(np.int16)

    ds.PixelData = arr.tobytes()
    out = io.BytesIO()
    pydicom.dcmwrite(out, ds, enforce_file_format=True)
    return out.getvalue()


def _make_mock_ct_client() -> MockDictionaryClient:
    ciod = CiodSpecification(
        sop_class_uid="1.2.840.10008.5.1.4.1.1.2",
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
        ),
    )
    return MockDictionaryClient(
        dictionary_version="2026a",
        ciods={ciod.sop_class_uid: ciod},
        container_elements={
            "patient": (
                ElementRequirementSpec(
                    path="patient:00100010", tag="00100010", keyword="PatientName", requirement_type="2"
                ),
                ElementRequirementSpec(
                    path="patient:00100020", tag="00100020", keyword="PatientID", requirement_type="2"
                ),
            ),
            "sop-common": (
                ElementRequirementSpec(
                    path="sop-common:00080016", tag="00080016", keyword="SOPClassUID", requirement_type="1"
                ),
                ElementRequirementSpec(
                    path="sop-common:00080018", tag="00080018", keyword="SOPInstanceUID", requirement_type="1"
                ),
            ),
        },
        elements={
            "00100010": ElementDictionaryEntry(
                tag="00100010",
                keyword="PatientName",
                allowed_vrs=("PN",),
                vm_spec="1",
                ps315_confidentiality_basic=True,
            ),
        },
    )


def test_csv_report_writer_phi_redaction_and_ttl_report_store(tmp_path: Path) -> None:
    report_root = tmp_path / "reports"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        REPORT_DIR=str(report_root),
        REPORT_TTL_SEC=60,
        REDACT_PHI=True,
    )
    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=settings)
    ct_bytes = _build_ct_slice_bytes(sop_instance_uid="1.2.3.9001")

    res_redacted = validator.validate_file(
        ct_bytes,
        ValidationOptions(run_id="run-redacted", redact_phi=True, write_csv_reports=True),
    )
    assert res_redacted.csv_streams is not None
    assert "Doe^Jane" not in (res_redacted.csv_streams.element_csv or "")
    assert "[REDACTED]" in (res_redacted.csv_streams.element_csv or "")
    assert res_redacted.report_paths is not None
    assert res_redacted.expires_at is not None

    iod_reader = list(csv.reader(io.StringIO(res_redacted.csv_streams.iod_csv or "")))
    elem_reader = list(csv.reader(io.StringIO(res_redacted.csv_streams.element_csv or "")))
    pix_reader = list(csv.reader(io.StringIO(res_redacted.csv_streams.pixel_csv or "")))
    assert tuple(iod_reader[0]) == IOD_CSV_COLUMNS
    assert tuple(elem_reader[0]) == ELEMENT_CSV_COLUMNS
    assert tuple(pix_reader[0]) == PIXEL_CSV_COLUMNS
    assert len(pix_reader) == 2

    # Unredacted explicit opt-out
    res_unredacted = validator.validate_file(
        ct_bytes,
        ValidationOptions(run_id="run-raw", redact_phi=False, write_csv_reports=False),
    )
    assert res_unredacted.csv_streams is not None
    assert "Doe^Jane" in (res_unredacted.csv_streams.element_csv or "")

    # TTL store lookup, path traversal rejection, and TTL purge
    store = TtlReportStoreService(settings=settings)
    resolved_elem = store.resolve_report_path("run-redacted", "elements")
    assert resolved_elem == res_redacted.report_paths.element_csv_path

    with pytest.raises(ReportNotFoundError):
        store.resolve_report_path("../escape", "iod")
    with pytest.raises(ReportNotFoundError):
        store.resolve_report_path("run-redacted", "unknown_type")

    writer = CsvReportWriterService(settings=settings)
    expired_paths = writer.write_run_reports(
        run_id="run-expired",
        iod_assessments=(),
        element_assessments=(),
        frame_assessments=(),
    )
    old_mtime = time.time() - 3600.0
    os.utime(expired_paths.report_dir, (old_mtime, old_mtime))

    purged = store.purge_expired_reports()
    assert purged == 1
    assert not expired_paths.report_dir.exists()
    assert store.delete_run_reports("run-redacted") is True
    assert store.delete_run_reports("run-redacted") is False


def test_compliance_validator_batch_series_aggregation_and_batch_job_service(tmp_path: Path) -> None:
    series_dir = tmp_path / "ct_series"
    series_dir.mkdir()
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        ALLOWED_INPUT_DIRS=(str(series_dir),),
        REPORT_DIR=str(tmp_path / "reports"),
    )

    # 6-slice CT series where slice 1 and slice 6 are -1024 HU air boundary slices
    for idx in range(1, 7):
        is_edge_air = idx in (1, 6)
        slice_path = series_dir / f"slice_{idx:02d}.dcm"
        slice_path.write_bytes(
            _build_ct_slice_bytes(
                sop_instance_uid=f"1.2.3.800.{idx}",
                instance_number=idx,
                is_air_rail=is_edge_air,
            )
        )

    validator = ComplianceValidator(dictionary_client=_make_mock_ct_client(), settings=settings)
    batch_res = validator.validate_batch(series_dir, ValidationOptions(run_id="batch-ct-6"))

    assert batch_res.instances_evaluated == 6
    assert batch_res.part10_valid_count == 6
    assert batch_res.quality_gate_summary.total_evaluated == 6
    assert batch_res.quality_gate_summary.bad_count == 0
    assert batch_res.quality_gate_summary.suspect_count == 2
    assert batch_res.quality_gate_summary.good_count == 4

    first_frame = batch_res.file_results[0].frame_assessments[0]
    assert first_frame.gate_status == GateStatus.SUSPECT
    assert first_frame.defect_codes == (DefectCode.BOUNDARY_AIR_SLICE, DefectCode.UNIFORM_GRAY)
    assert batch_res.csv_streams is not None
    assert "BOUNDARY_AIR_SLICE;UNIFORM_GRAY" in (batch_res.csv_streams.pixel_csv or "")

    # Exercise asynchronous BatchJobService coordinator
    job_service = BatchJobService(validator=validator, max_workers=2)
    job = job_service.submit_batch_job(series_dir, ValidationOptions(run_id="async-job-1"))
    final_state = job_service.wait_for_job(job.job_id, timeout=10.0)
    assert final_state is not None
    assert final_state.status == JobStatus.COMPLETED
    assert final_state.total_instances == 6
    assert final_state.processed_instances == 6
    assert final_state.completed_at is not None
    assert final_state.quality_gate_summary is not None
    assert final_state.result is not None
    assert len(job_service.list_jobs()) == 1


def test_compliance_validator_fails_fast_on_dictionary_service_outage(tmp_path: Path) -> None:
    from gosmart_dck.service.ingest_service import DicomIngestService
    from gosmart_dck.service.storage_manager import StorageManager

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    validator = ComplianceValidator(dictionary_client=_OutageDictionaryClient(), settings=settings)
    ct_bytes = _build_ct_slice_bytes(sop_instance_uid="1.2.3.9999")

    with pytest.raises(DictionaryServiceError, match="connection refused"):
        validator.validate_file(ct_bytes, ValidationOptions(run_id="outage-file-run", write_csv_reports=False))

    dcm_path = tmp_path / "slice.dcm"
    dcm_path.write_bytes(ct_bytes)
    with pytest.raises(DictionaryServiceError, match="connection refused"):
        validator.validate_batch(tmp_path, ValidationOptions(run_id="outage-batch-run", write_csv_reports=False))

    storage = StorageManager(settings=settings)
    ingest = DicomIngestService(storage_manager=storage, settings=settings)
    ingested = ingest.ingest(upload_streams=[("slice.dcm", io.BytesIO(ct_bytes))], uris=())
    with pytest.raises(DictionaryServiceError, match="connection refused"):
        validator.analyze_run(run_id=ingested.run_id, storage_manager=storage)
