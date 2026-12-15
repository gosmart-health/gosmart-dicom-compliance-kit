"""FastAPI endpoint tests for unified /api/v1/validate (POST, GET, DELETE) with offline MockDictionaryClient."""

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from models.dictionary import (
    CiodSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)

from gosmart_dck.core.config import Settings
from gosmart_dck.main import create_app
from gosmart_dck.service.dictionary_service import MockDictionaryClient
from gosmart_dck.service.storage_manager import StorageManager
from tests.unit.test_ingest_service import build_headerless_dicom_bytes, build_synthetic_part10_bytes


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def _make_ct_mock_dictionary() -> MockDictionaryClient:
    ct_ciod = CiodSpecification(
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
                module_id="general-series",
                module_name="General Series",
                information_entity="Series",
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
                path="patient:00100010", tag="00100010", keyword="PatientName", requirement_type="2"
            ),
            ElementRequirementSpec(path="patient:00100020", tag="00100020", keyword="PatientID", requirement_type="2"),
        ),
        "general-series": (
            ElementRequirementSpec(
                path="general-series:00080060", tag="00080060", keyword="Modality", requirement_type="1"
            ),
            ElementRequirementSpec(
                path="general-series:0020000E", tag="0020000E", keyword="SeriesInstanceUID", requirement_type="1"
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
    }
    elements = {
        "00100010": ElementDictionaryEntry(
            tag="00100010",
            keyword="PatientName",
            allowed_vrs=("PN",),
            vm_spec="1",
            ps315_confidentiality_basic=True,
        ),
    }
    return MockDictionaryClient(
        dictionary_version="2026a-mock",
        ciods={ct_ciod.sop_class_uid: ct_ciod},
        container_elements=container_elements,
        elements=elements,
    )


def test_post_validate_multipart_files_runs_4_stage_analysis_and_get_delete_lifecycle() -> None:
    settings = _make_settings()
    storage = StorageManager(settings=settings)
    mock_dict = _make_ct_mock_dictionary()
    app = create_app(settings=settings, storage_manager=storage, dictionary_client=mock_dict)

    part10_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.501")
    headerless_bytes = build_headerless_dicom_bytes(sop_instance_uid="1.2.3.502")

    with TestClient(app) as client:
        # Verify OpenAPI contains non-clinical disclaimer and dual media-type requestBody
        openapi = client.get("/openapi.json").json()
        assert "not intended for clinical production" in openapi["info"]["description"].lower()
        validate_content = openapi["paths"]["/api/v1/validate"]["post"]["requestBody"]["content"]
        assert "multipart/form-data" in validate_content
        assert "application/json" in validate_content

        post_resp = client.post(
            "/api/v1/validate",
            files=[
                ("files", ("ct_part10.dcm", part10_bytes, "application/dicom")),
                ("files", ("ct_headerless.dcm", headerless_bytes, "application/dicom")),
            ],
        )
        assert post_resp.status_code == 200
        body = post_resp.json()
        run_id = body["run_id"]
        assert body["status"] == "COMPLETED"
        assert body["total_submitted"] == 2
        assert body["succeeded_count"] == 2
        assert body["failed_count"] == 0
        assert len(body["results"]) == 2
        assert body["results"][0]["status"] == "COMPLETED"
        assert body["results"][0]["warnings"] == []
        assert len(body["results"][1]["warnings"]) >= 1

        for idx in (0, 1):
            streams = body["results"][idx]["csv_streams"]
            assert streams["iod_csv"].startswith("run_id,instance_uid,series_uid,file_name,sop_class_uid,ciod_name,")
            assert streams["element_csv"].startswith("run_id,instance_uid,module_or_macro,attribute_path,tag,keyword,")
            assert streams["pixel_csv"].startswith("run_id,instance_uid,series_uid,modality,transfer_syntax_uid,")
        assert "[REDACTED]" in body["results"][0]["csv_streams"]["element_csv"]
        assert "SYNTHETIC-TEST-001" not in body["results"][0]["csv_streams"]["element_csv"]

        # Verify parsed pydicom.Dataset objects remain retained in StorageManager by default
        tracked = storage.get_run(run_id)
        assert len(tracked) == 2
        assert tracked[0].dataset is not None
        assert tracked[1].dataset is not None

        # GET /api/v1/validate/{run_id} returns COMPLETED status and inline CSV strings
        get_resp = client.get(f"/api/v1/validate/{run_id}")
        assert get_resp.status_code == 200
        fetched_body = get_resp.json()
        assert fetched_body["status"] == "COMPLETED"
        assert fetched_body["results"][0]["status"] == "COMPLETED"
        assert "CT Image" in fetched_body["results"][0]["csv_streams"]["iod_csv"]

        # DELETE /api/v1/validate/{run_id} purges tracked resources immediately
        del_resp = client.delete(f"/api/v1/validate/{run_id}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"run_id": run_id, "deleted_count": 2, "status": "PURGED"}

        assert client.get(f"/api/v1/validate/{run_id}").status_code == 404
        assert client.delete(f"/api/v1/validate/{run_id}").status_code == 404


def test_post_validate_releases_dataset_when_configured() -> None:
    settings = _make_settings(RELEASE_DATASET_AFTER_ANALYSIS=True)
    storage = StorageManager(settings=settings)
    app = create_app(settings=settings, storage_manager=storage, dictionary_client=_make_ct_mock_dictionary())

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/validate",
            files=[("files", ("ct_part10.dcm", build_synthetic_part10_bytes(), "application/dicom"))],
        )
        assert resp.status_code == 200
        run_id = resp.json()["run_id"]
        tracked = storage.get_run(run_id)
        assert len(tracked) == 1
        assert tracked[0].dataset is None
        assert tracked[0].csv_streams.iod_csv is not None


def test_post_validate_json_uris_local_and_remote(tmp_path: Path) -> None:
    local_file = tmp_path / "local_slice.dcm"
    local_file.write_bytes(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.601"))
    remote_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.602")

    def _mock_remote(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dicom/remote_slice.dcm":
            return httpx.Response(200, content=remote_bytes)
        return httpx.Response(404)

    settings = _make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),))
    app = create_app(
        settings=settings,
        dictionary_client=_make_ct_mock_dictionary(),
        http_transport=httpx.MockTransport(_mock_remote),
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/validate",
            json={
                "uris": [
                    local_file.resolve().as_uri(),
                    "https://fixtures.gosmart.internal/dicom/remote_slice.dcm",
                    "https://fixtures.gosmart.internal/dicom/missing.dcm",
                ],
                "options": {"redact_phi": True, "evaluate_pixels": True, "run_id": "custom-run-42"},
            },
        )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["run_id"] == "custom-run-42"
        assert payload["status"] == "PARTIAL_FAILURE"
        assert payload["total_submitted"] == 3
        assert payload["succeeded_count"] == 2
        assert payload["failed_count"] == 1
        assert [r["status"] for r in payload["results"]] == ["COMPLETED", "COMPLETED", "FAILED"]
        assert payload["results"][0]["source_label"] == "local_slice.dcm"
        assert payload["results"][0]["csv_streams"]["iod_csv"] is not None
        assert payload["results"][2]["csv_streams"]["iod_csv"] is None


def test_post_validate_combined_multipart_files_and_uris_together(tmp_path: Path) -> None:
    local_file = tmp_path / "combo_local.dcm"
    local_file.write_bytes(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.701"))
    remote_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.702")
    upload_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.703")

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, content=remote_bytes))
    settings = _make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),))
    app = create_app(
        settings=settings,
        dictionary_client=_make_ct_mock_dictionary(),
        http_transport=transport,
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/validate",
            files=[("files", ("combo_upload.dcm", upload_bytes, "application/dicom"))],
            data={
                "uris": json.dumps([str(local_file), "https://remote.internal/combo_remote.dcm"]),
                "redact_phi": "true",
                "run_id": "combo-run-1",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["run_id"] == "combo-run-1"
        assert body["status"] == "COMPLETED"
        assert body["total_submitted"] == 3
        assert [r["source_kind"] for r in body["results"]] == ["MULTIPART", "LOCAL_FILE", "REMOTE_URI"]
        assert all(r["status"] == "COMPLETED" for r in body["results"])


def test_post_validate_request_level_validation_errors() -> None:
    settings = _make_settings(MAX_FILES_PER_REQUEST=2)
    app = create_app(settings=settings, dictionary_client=_make_ct_mock_dictionary())

    with TestClient(app) as client:
        # Unsupported media type
        resp_media = client.post(
            "/api/v1/validate",
            content=b"plain text",
            headers={"Content-Type": "text/plain"},
        )
        assert resp_media.status_code == 415

        # Empty multipart submission
        resp_empty_form = client.post("/api/v1/validate", data={"redact_phi": "true"})
        assert resp_empty_form.status_code == 400

        # Exceeding MAX_FILES_PER_REQUEST
        resp_too_many = client.post(
            "/api/v1/validate",
            json={"uris": ["https://a/1.dcm", "https://a/2.dcm", "https://a/3.dcm"]},
        )
        assert resp_too_many.status_code == 400
        assert "exceeds maximum limit of 2" in resp_too_many.json()["detail"]

        # Empty JSON uris array
        resp_empty_json = client.post("/api/v1/validate", json={"uris": []})
        assert resp_empty_json.status_code == 422


def test_post_validate_returns_503_when_dictionary_service_unavailable() -> None:
    from gosmart_dck.core.exceptions import DictionaryServiceError

    class _UnavailableDict:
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

    settings = _make_settings()
    app = create_app(settings=settings, dictionary_client=_UnavailableDict())

    with TestClient(app) as client:
        upload_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.905")
        resp = client.post(
            "/api/v1/validate",
            files=[("files", ("slice.dcm", upload_bytes, "application/dicom"))],
        )
        assert resp.status_code == 503
        assert "GoSmart Dictionary Service is required" in resp.json()["detail"]


def test_post_validate_patient_name_policy_per_request_override(tmp_path: Path) -> None:
    import io

    import pydicom

    from gosmart_dck.core.config import PatientNamePolicy

    base_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.906")
    ds = pydicom.dcmread(io.BytesIO(base_bytes))
    ds.PatientName = "Doe^Jane"
    buf = io.BytesIO()
    pydicom.dcmwrite(buf, ds, enforce_file_format=True)
    part10_bytes = buf.getvalue()

    local_file = tmp_path / "pn_slice.dcm"
    local_file.write_bytes(part10_bytes)

    settings = _make_settings(
        ALLOWED_INPUT_DIRS=(str(tmp_path),),
        PATIENT_NAME_POLICY=PatientNamePolicy.STANDARD,
    )
    app = create_app(settings=settings, dictionary_client=_make_ct_mock_dictionary())

    with TestClient(app) as client:
        # 1. Multipart form override: strict catches missing Ideographic/Phonetic groups even when default is standard
        strict_resp = client.post(
            "/api/v1/validate",
            files=[("files", ("pn_slice.dcm", part10_bytes, "application/dicom"))],
            data={"patient_name_policy": "strict"},
        )
        assert strict_resp.status_code == 200
        strict_elem_csv = strict_resp.json()["results"][0]["csv_streams"]["element_csv"]
        assert "PN_MISSING_IDEOGRAPHIC_GROUP" in strict_elem_csv
        assert "PN_MISSING_PHONETIC_GROUP" in strict_elem_csv

        # 2. JSON options override: standard disables strict checks and records skip note in element_csv
        std_resp = client.post(
            "/api/v1/validate",
            json={
                "uris": [local_file.resolve().as_uri()],
                "options": {"patient_name_policy": "standard"},
            },
        )
        assert std_resp.status_code == 200
        std_elem_csv = std_resp.json()["results"][0]["csv_streams"]["element_csv"]
        assert "PN_MISSING_PHONETIC_GROUP" not in std_elem_csv
        assert "INFO[PN_EXTENDED_CHECK_SKIPPED]" in std_elem_csv
