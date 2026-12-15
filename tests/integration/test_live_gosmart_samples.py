"""Live end-to-end integration tests exercising all 22 permanent GoSmart sample DICOM URLs."""

import csv
import io
from typing import Final

import pytest
from fastapi.testclient import TestClient

from gosmart_dck.core.config import Settings
from gosmart_dck.main import create_app
from gosmart_dck.service.report_service import ELEMENT_CSV_COLUMNS, IOD_CSV_COLUMNS, PIXEL_CSV_COLUMNS

SAMPLE_CR_URL: Final[str] = "https://gosmart.health/media/dicom/sample_cr/cr.dcm"

SAMPLE_US_URL: Final[str] = "https://gosmart.health/media/dicom/sample_us/us.dcm"

SAMPLE_MR_URLS: Final[tuple[str, ...]] = (
    "https://gosmart.health/media/dicom/sample_mr/IM_0001",
    "https://gosmart.health/media/dicom/sample_mr/IM_0002",
    "https://gosmart.health/media/dicom/sample_mr/IM_0003",
    "https://gosmart.health/media/dicom/sample_mr/IM_0004",
    "https://gosmart.health/media/dicom/sample_mr/IM_0005",
    "https://gosmart.health/media/dicom/sample_mr/IM_0006",
    "https://gosmart.health/media/dicom/sample_mr/IM_0007",
    "https://gosmart.health/media/dicom/sample_mr/IM_0008",
    "https://gosmart.health/media/dicom/sample_mr/IM_0009",
    "https://gosmart.health/media/dicom/sample_mr/IM_0010",
)

SAMPLE_CT_URLS: Final[tuple[str, ...]] = (
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687886.898476.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687887.216786.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687887.548548.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687887.856015.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687888.192302.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687888.557587.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687888.899274.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687889.211851.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687889.533618.dcm",
    "https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687889.867282.dcm",
)


@pytest.fixture(scope="module")
def live_client() -> TestClient:
    """Shared FastAPI TestClient preserving InMemoryDictionaryCache across all 22 live sample fixtures."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app = create_app(settings=settings)
    return TestClient(app)


def _assert_valid_csv_streams(
    csv_streams: dict[str, str | None],
) -> tuple[list[list[str]], list[list[str]], list[list[str]]]:
    iod_text = csv_streams.get("iod_csv")
    elem_text = csv_streams.get("element_csv")
    pix_text = csv_streams.get("pixel_csv")
    assert isinstance(iod_text, str) and len(iod_text) > 0
    assert isinstance(elem_text, str) and len(elem_text) > 0
    assert isinstance(pix_text, str) and len(pix_text) > 0

    iod_rows = list(csv.reader(io.StringIO(iod_text)))
    elem_rows = list(csv.reader(io.StringIO(elem_text)))
    pix_rows = list(csv.reader(io.StringIO(pix_text)))

    assert tuple(iod_rows[0]) == IOD_CSV_COLUMNS
    assert tuple(elem_rows[0]) == ELEMENT_CSV_COLUMNS
    assert tuple(pix_rows[0]) == PIXEL_CSV_COLUMNS
    assert len(iod_rows) > 1
    assert len(elem_rows) > 1
    assert len(pix_rows) >= 2
    return iod_rows, elem_rows, pix_rows


@pytest.mark.integration
def test_live_cr_and_us_single_instance_validation(live_client: TestClient) -> None:
    resp = live_client.post(
        "/api/v1/validate",
        json={"uris": [SAMPLE_CR_URL, SAMPLE_US_URL], "options": {"redact_phi": True, "evaluate_pixels": True}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "COMPLETED"
    assert body["total_submitted"] == 2
    assert body["succeeded_count"] == 2
    assert body["failed_count"] == 0

    cr_res, us_res = body["results"]
    assert cr_res["status"] == "COMPLETED"
    _, _, cr_pix = _assert_valid_csv_streams(cr_res["csv_streams"])
    assert "CR" in cr_pix[1]
    assert "GOOD" in cr_pix[1]

    assert us_res["status"] == "COMPLETED"
    _, _, us_pix = _assert_valid_csv_streams(us_res["csv_streams"])
    # sample_us/us.dcm is a 28-frame JPEG Baseline (1.2.840.10008.1.2.4.50) YBR_FULL_422 cine loop
    us_header = us_pix[0]
    us_data_rows = us_pix[1:]
    assert len(us_data_rows) == 28
    decode_col = us_header.index("decode_status")
    gate_col = us_header.index("gate_status")
    ts_col = us_header.index("transfer_syntax_uid")
    assert all(row[ts_col] == "1.2.840.10008.1.2.4.50" for row in us_data_rows)
    assert all(row[decode_col] == "OK" for row in us_data_rows)
    assert all(row[gate_col] == "GOOD" for row in us_data_rows)

    run_id = body["run_id"]
    assert live_client.get(f"/api/v1/validate/{run_id}").status_code == 200
    assert live_client.delete(f"/api/v1/validate/{run_id}").status_code == 200


@pytest.mark.integration
def test_live_mr_10_slice_series_validation(live_client: TestClient) -> None:
    resp = live_client.post(
        "/api/v1/validate",
        json={"uris": list(SAMPLE_MR_URLS), "options": {"redact_phi": True, "evaluate_pixels": True}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "COMPLETED"
    assert body["total_submitted"] == 10
    assert body["succeeded_count"] == 10
    assert body["failed_count"] == 0

    for item in body["results"]:
        assert item["status"] == "COMPLETED"
        _, _, pix_rows = _assert_valid_csv_streams(item["csv_streams"])
        assert "MR" in pix_rows[1]
        assert "GOOD" in pix_rows[1]

    run_id = body["run_id"]
    assert live_client.delete(f"/api/v1/validate/{run_id}").status_code == 200


@pytest.mark.integration
def test_live_ct_10_slice_headerless_series_validation(live_client: TestClient) -> None:
    resp = live_client.post(
        "/api/v1/validate",
        json={"uris": list(SAMPLE_CT_URLS), "options": {"redact_phi": True, "evaluate_pixels": True}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "COMPLETED"
    assert body["total_submitted"] == 10
    assert body["succeeded_count"] == 10
    assert body["failed_count"] == 0

    for item in body["results"]:
        assert item["status"] == "COMPLETED"
        # Headerless CT streams emit gentle Part-10 preamble/File Meta warnings while completing Stages 2-4
        assert len(item["warnings"]) >= 1
        _, _, pix_rows = _assert_valid_csv_streams(item["csv_streams"])
        assert "CT" in pix_rows[1]
        assert "GOOD" in pix_rows[1]

    run_id = body["run_id"]
    assert live_client.delete(f"/api/v1/validate/{run_id}").status_code == 200
