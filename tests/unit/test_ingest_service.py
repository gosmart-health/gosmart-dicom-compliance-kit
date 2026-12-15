"""Unit tests for DicomIngestService (multipart streams, local URIs, remote URIs, best-effort continuation)."""

from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from gosmart_dck.core.config import Settings
from gosmart_dck.model.storage import ResourceAnalysisStatus, ResourceSourceKind, RunOverallStatus
from gosmart_dck.service.ingest_service import DicomIngestService
from gosmart_dck.service.storage_manager import StorageManager

CT_SOP_CLASS_UID = "1.2.840.10008.5.1.4.1.1.2"


def build_synthetic_part10_bytes(
    *,
    sop_instance_uid: str = "1.2.826.0.1.3680043.8.498.1001",
    series_instance_uid: str = "1.2.826.0.1.3680043.8.498.2001",
    modality: str = "CT",
) -> bytes:
    """Create a 100% synthetic in-memory Part-10 DICOM binary stream with zero real PHI."""
    file_meta = FileMetaDataset()
    file_meta.FileMetaInformationVersion = b"\x00\x01"
    file_meta.MediaStorageSOPClassUID = CT_SOP_CLASS_UID
    file_meta.MediaStorageSOPInstanceUID = sop_instance_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = "1.2.826.0.1.3680043.8.498.9999"

    buf = BytesIO()
    ds = FileDataset(buf, {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = CT_SOP_CLASS_UID
    ds.SOPInstanceUID = sop_instance_uid
    ds.SeriesInstanceUID = series_instance_uid
    ds.Modality = modality
    ds.PatientID = "SYNTHETIC-TEST-001"
    ds.Rows = 4
    ds.Columns = 4
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelData = bytes(range(16))

    pydicom.dcmwrite(buf, ds, enforce_file_format=True)
    return buf.getvalue()


def build_headerless_dicom_bytes(
    *,
    sop_instance_uid: str = "1.2.826.0.1.3680043.8.498.3001",
) -> bytes:
    """Create a synthetic headerless DICOM stream (missing 128-byte preamble and 'DICM' prefix)."""
    ds = Dataset()
    ds.SOPClassUID = CT_SOP_CLASS_UID
    ds.SOPInstanceUID = sop_instance_uid
    ds.Modality = "CT"
    ds.Rows = 2
    ds.Columns = 2

    buf = BytesIO()
    pydicom.dcmwrite(
        buf,
        ds,
        implicit_vr=False,
        little_endian=True,
        enforce_file_format=False,
    )
    return buf.getvalue()


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_ingest_valid_part10_stream_stores_parsed_dataset_only() -> None:
    settings = _make_settings()
    storage = StorageManager(settings=settings)
    service = DicomIngestService(settings=settings, storage_manager=storage)

    raw_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.4.5")
    response = service.ingest(upload_streams=[("../../client/dir/slice_01.dcm", BytesIO(raw_bytes))])

    assert response.status == RunOverallStatus.INGESTED
    assert response.total_submitted == 1
    assert response.succeeded_count == 1
    assert response.failed_count == 0

    item = response.results[0]
    assert item.source_kind == ResourceSourceKind.MULTIPART
    assert item.source_label == "slice_01.dcm"
    assert item.status == ResourceAnalysisStatus.INGESTED
    assert item.has_preamble is True
    assert item.has_dicm_magic is True
    assert item.warnings == ()
    assert item.sop_class_uid == CT_SOP_CLASS_UID
    assert item.sop_instance_uid == "1.2.3.4.5"
    assert item.transfer_syntax_uid == str(ExplicitVRLittleEndian)

    tracked = storage.get(item.resource_id)
    assert tracked is not None
    assert isinstance(tracked.dataset, Dataset)
    assert tracked.dataset.Modality == "CT"
    assert not hasattr(tracked, "raw_bytes")


def test_ingest_headerless_dicom_emits_gentle_warning_and_continues() -> None:
    settings = _make_settings()
    storage = StorageManager(settings=settings)
    service = DicomIngestService(settings=settings, storage_manager=storage)

    headerless = build_headerless_dicom_bytes(sop_instance_uid="1.2.3.999")
    assert headerless[128:132] != b"DICM"

    response = service.ingest(upload_streams=[("legacy_no_preamble.dcm", BytesIO(headerless))])

    assert response.status == RunOverallStatus.INGESTED
    assert response.succeeded_count == 1
    result = response.results[0]
    assert result.status == ResourceAnalysisStatus.INGESTED
    assert result.has_dicm_magic is False
    assert len(result.warnings) == 1
    assert "preamble" in result.warnings[0].lower()

    tracked = storage.get(result.resource_id)
    assert tracked is not None and tracked.dataset is not None
    assert str(tracked.dataset.SOPInstanceUID) == "1.2.3.999"


def test_ingest_remote_uris_enabled_by_default_and_strips_url_secrets() -> None:
    dcm_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.777")

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/studies/ct_01.dcm":
            return httpx.Response(200, content=dcm_bytes)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(_handler)
    settings = _make_settings()
    assert settings.ALLOW_REMOTE_URIS is True
    service = DicomIngestService(settings=settings, http_transport=transport)

    presigned_url = "https://user:supersecret@pacs.example.internal:8443/studies/ct_01.dcm?sig=SECRET_TOKEN#frag"
    response = service.ingest(uris=[presigned_url])

    assert response.status == RunOverallStatus.INGESTED
    item = response.results[0]
    assert item.source_kind == ResourceSourceKind.REMOTE_URI
    assert item.source_label == "https://pacs.example.internal:8443/studies/ct_01.dcm"
    assert "supersecret" not in item.source_label
    assert "SECRET_TOKEN" not in item.source_label
    assert item.sop_instance_uid == "1.2.3.777"


def test_ingest_remote_uri_policy_and_midstream_size_limit() -> None:
    oversized_bytes = b"\x00" * (1024 * 1024 + 64)

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=oversized_bytes)

    transport = httpx.MockTransport(_handler)

    disabled_service = DicomIngestService(
        settings=_make_settings(ALLOW_REMOTE_URIS=False),
        http_transport=transport,
    )
    resp_disabled = disabled_service.ingest(uris=["https://example.org/a.dcm"])
    assert resp_disabled.status == RunOverallStatus.FAILED
    assert "ALLOW_REMOTE_URIS=False" in resp_disabled.results[0].message

    host_restricted = DicomIngestService(
        settings=_make_settings(ALLOWED_REMOTE_HOSTS=("trusted.local",)),
        http_transport=transport,
    )
    resp_host = host_restricted.ingest(uris=["https://untrusted.example.org/a.dcm"])
    assert resp_host.status == RunOverallStatus.FAILED
    assert "GOSMART_DCK_ALLOWED_REMOTE_HOSTS" in resp_host.results[0].message

    size_limited = DicomIngestService(
        settings=_make_settings(MAX_UPLOAD_MB=1),
        http_transport=transport,
    )
    resp_oversize = size_limited.ingest(uris=["https://example.org/huge.dcm"])
    assert resp_oversize.status == RunOverallStatus.FAILED
    assert "1 MiB" in resp_oversize.results[0].message


def test_ingest_mixed_batch_continues_past_failures_without_stopping(tmp_path: Path) -> None:
    local_dcm = tmp_path / "local_ok.dcm"
    local_dcm.write_bytes(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.101"))

    remote_dcm = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.102")

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok.dcm":
            return httpx.Response(200, content=remote_dcm)
        return httpx.Response(503, text="upstream unavailable")

    settings = _make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),))
    storage = StorageManager(settings=settings)
    service = DicomIngestService(
        settings=settings,
        storage_manager=storage,
        http_transport=httpx.MockTransport(_handler),
    )

    response = service.ingest(
        upload_streams=[
            ("corrupt_garbage.txt", BytesIO(b"definitely not a dicom stream!")),
            ("empty.dcm", BytesIO(b"")),
            ("stream_ok.dcm", BytesIO(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.100"))),
        ],
        uris=[
            str(local_dcm),
            str(tmp_path / "../outside_escape.dcm"),
            "https://qa.internal/fail.dcm",
            "https://qa.internal/ok.dcm",
        ],
    )

    assert response.status == RunOverallStatus.PARTIAL_FAILURE
    assert response.total_submitted == 7
    assert response.succeeded_count == 3
    assert response.failed_count == 4

    statuses = [item.status for item in response.results]
    assert statuses == [
        ResourceAnalysisStatus.FAILED,
        ResourceAnalysisStatus.FAILED,
        ResourceAnalysisStatus.INGESTED,
        ResourceAnalysisStatus.INGESTED,
        ResourceAnalysisStatus.FAILED,
        ResourceAnalysisStatus.FAILED,
        ResourceAnalysisStatus.INGESTED,
    ]
    # Verify local filesystem directory paths are never leaked in source_label
    assert response.results[3].source_label == "local_ok.dcm"
    assert str(tmp_path) not in response.results[3].source_label
