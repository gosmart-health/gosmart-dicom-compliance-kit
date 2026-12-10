"""FastAPI endpoint tests for unified /api/v1/validate (POST, GET, DELETE)."""

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from gosmart_dck.core.config import Settings
from gosmart_dck.main import create_app
from gosmart_dck.model.storage import CsvReportStreams, ResourceAnalysisStatus
from gosmart_dck.service.storage_manager import StorageManager
from tests.unit.test_ingest_service import build_headerless_dicom_bytes, build_synthetic_part10_bytes


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_post_validate_multipart_files_and_get_delete_lifecycle() -> None:
    settings = _make_settings()
    storage = StorageManager(settings=settings)
    app = create_app(settings=settings, storage_manager=storage)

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
        assert body["status"] == "INGESTED"
        assert body["total_submitted"] == 2
        assert body["succeeded_count"] == 2
        assert body["failed_count"] == 0
        assert len(body["results"]) == 2
        assert body["results"][0]["warnings"] == []
        assert len(body["results"][1]["warnings"]) == 1
        assert body["results"][0]["csv_streams"] == {
            "iod_csv": None,
            "element_csv": None,
            "pixel_csv": None,
        }

        # Verify parsed pydicom.Dataset objects reside in StorageManager ready for analysis
        tracked = storage.get_run(run_id)
        assert len(tracked) == 2
        assert tracked[0].dataset is not None
        assert tracked[1].dataset is not None

        # Simulate analysis engine populating inline CSV strings
        storage.update_analysis(
            tracked[0].resource_id,
            status=ResourceAnalysisStatus.COMPLETED,
            message="4-stage validation passed.",
            csv_streams=CsvReportStreams(
                iod_csv="run_id,container_name,compliance_status\n",
                element_csv="run_id,tag,compliance_status\n",
                pixel_csv="run_id,frame_index,gate_status\n",
            ),
            release_dataset=True,
        )

        # GET /api/v1/validate/{run_id} returns updated status and inline CSV strings
        get_resp = client.get(f"/api/v1/validate/{run_id}")
        assert get_resp.status_code == 200
        fetched_body = get_resp.json()
        assert fetched_body["results"][0]["status"] == "COMPLETED"
        assert fetched_body["results"][0]["csv_streams"]["iod_csv"].startswith("run_id,container_name")

        # DELETE /api/v1/validate/{run_id} purges tracked resources immediately
        del_resp = client.delete(f"/api/v1/validate/{run_id}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"run_id": run_id, "deleted_count": 2, "status": "PURGED"}

        assert client.get(f"/api/v1/validate/{run_id}").status_code == 404
        assert client.delete(f"/api/v1/validate/{run_id}").status_code == 404


def test_post_validate_json_uris_local_and_remote(tmp_path: Path) -> None:
    local_file = tmp_path / "local_slice.dcm"
    local_file.write_bytes(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.601"))
    remote_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.602")

    def _mock_remote(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dicom/remote_slice.dcm":
            return httpx.Response(200, content=remote_bytes)
        return httpx.Response(404)

    settings = _make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),))
    app = create_app(settings=settings, http_transport=httpx.MockTransport(_mock_remote))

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
        assert [r["status"] for r in payload["results"]] == ["INGESTED", "INGESTED", "FAILED"]
        assert payload["results"][0]["source_label"] == "local_slice.dcm"


def test_post_validate_combined_multipart_files_and_uris_together(tmp_path: Path) -> None:
    local_file = tmp_path / "combo_local.dcm"
    local_file.write_bytes(build_synthetic_part10_bytes(sop_instance_uid="1.2.3.701"))
    remote_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.702")
    upload_bytes = build_synthetic_part10_bytes(sop_instance_uid="1.2.3.703")

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, content=remote_bytes))
    settings = _make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),))
    app = create_app(settings=settings, http_transport=transport)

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
        assert body["status"] == "INGESTED"
        assert body["total_submitted"] == 3
        assert [r["source_kind"] for r in body["results"]] == ["MULTIPART", "LOCAL_FILE", "REMOTE_URI"]


def test_post_validate_request_level_validation_errors() -> None:
    settings = _make_settings(MAX_FILES_PER_REQUEST=2)
    app = create_app(settings=settings)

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
