"""Unit tests for StorageManager lifecycle, inline CSV streams, TTL purge, and capacity eviction."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydicom.dataset import Dataset

from gosmart_dck.core.config import Settings
from gosmart_dck.core.exceptions import ReportNotFoundError
from gosmart_dck.model.storage import (
    CsvReportStreams,
    ResourceAnalysisStatus,
    ResourceSourceKind,
    RunOverallStatus,
    TrackedValidationResource,
)
from gosmart_dck.service.storage_manager import StorageManager


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def _make_resource(
    resource_id: str,
    run_id: str = "run-1",
    *,
    status: ResourceAnalysisStatus = ResourceAnalysisStatus.INGESTED,
    byte_size: int = 1024,
    ttl_sec: int = 3600,
    now: datetime | None = None,
    with_dataset: bool = True,
) -> TrackedValidationResource:
    created = now or datetime.now(UTC)
    numeric_suffix = sum(ord(ch) for ch in resource_id) + 1000
    instance_uid = f"1.2.826.0.1.3680043.8.498.{numeric_suffix}"
    ds = Dataset() if with_dataset else None
    if ds is not None:
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        ds.SOPInstanceUID = instance_uid
    return TrackedValidationResource(
        resource_id=resource_id,
        run_id=run_id,
        source_kind=ResourceSourceKind.MULTIPART,
        source_label=f"{resource_id}.dcm",
        status=status,
        message="Ready",
        created_at=created,
        updated_at=created,
        expires_at=created + timedelta(seconds=ttl_sec),
        byte_size=byte_size,
        dataset=ds,
        has_preamble=True,
        has_dicm_magic=True,
        sop_class_uid="1.2.840.10008.5.1.4.1.1.2",
        sop_instance_uid=instance_uid,
    )


def test_storage_manager_register_update_csv_streams_and_release_dataset() -> None:
    manager = StorageManager(settings=_make_settings())
    rec = _make_resource("res-1", run_id="run-abc", byte_size=4096)
    manager.register(rec)

    assert manager.count == 1
    assert manager.total_memory_bytes == 4096
    fetched = manager.get("res-1")
    assert fetched is not None
    assert fetched.dataset is not None

    csv_streams = CsvReportStreams(
        iod_csv="run_id,container_name,compliance_status\nrun-abc,Patient,PASS\n",
        element_csv="run_id,tag,compliance_status\nrun-abc,(0010;0020),PASS\n",
        pixel_csv="run_id,frame_index,gate_status\nrun-abc,0,GOOD\n",
    )
    updated = manager.update_analysis(
        "res-1",
        status=ResourceAnalysisStatus.COMPLETED,
        message="Validation completed.",
        csv_streams=csv_streams,
    )
    assert updated.status == ResourceAnalysisStatus.COMPLETED
    assert updated.csv_streams == csv_streams
    assert manager.total_memory_bytes == 4096 + csv_streams.byte_length()

    released = manager.release_dataset("res-1")
    assert released.dataset is None
    assert released.csv_streams == csv_streams
    assert manager.total_memory_bytes == csv_streams.byte_length()

    run_resp = manager.build_run_response("run-abc")
    assert run_resp is not None
    assert run_resp.status == RunOverallStatus.COMPLETED
    assert len(run_resp.results) == 1
    assert run_resp.results[0].csv_streams.iod_csv == csv_streams.iod_csv


def test_storage_manager_ttl_purge_and_delete_run() -> None:
    base_time = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    manager = StorageManager(settings=_make_settings())

    short_lived = _make_resource("res-short", run_id="run-short", ttl_sec=60, now=base_time)
    long_lived = _make_resource("res-long", run_id="run-long", ttl_sec=3600, now=base_time)
    manager.register_batch((short_lived, long_lived), now=base_time)

    assert manager.count == 2

    purged = manager.purge_expired(now=base_time + timedelta(seconds=120))
    assert purged == 1
    assert manager.get("res-short") is None
    assert manager.build_run_response("run-short") is None
    assert manager.get("res-long") is not None

    deleted = manager.delete_run("run-long")
    assert deleted == 1
    assert manager.count == 0
    assert manager.delete_run("run-long") == 0


def test_storage_manager_evicts_oldest_when_max_items_or_max_memory_exceeded() -> None:
    base_time = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    manager = StorageManager(settings=_make_settings(STORAGE_MAX_ITEMS=2, STORAGE_MAX_MEMORY_MB=10))

    manager.register(_make_resource("res-1", run_id="r1", now=base_time), now=base_time)
    manager.register(_make_resource("res-2", run_id="r2", now=base_time), now=base_time)
    manager.register(_make_resource("res-3", run_id="r3", now=base_time), now=base_time)

    assert manager.count == 2
    assert manager.get("res-1") is None
    assert manager.get("res-2") is not None
    assert manager.get("res-3") is not None

    mem_manager = StorageManager(settings=_make_settings(STORAGE_MAX_ITEMS=50, STORAGE_MAX_MEMORY_MB=1))
    half_mib = 600 * 1024
    mem_manager.register(_make_resource("m1", run_id="mr1", byte_size=half_mib, now=base_time), now=base_time)
    mem_manager.register(_make_resource("m2", run_id="mr2", byte_size=half_mib, now=base_time), now=base_time)

    assert mem_manager.get("m1") is None
    assert mem_manager.get("m2") is not None


def test_storage_manager_protects_actively_analyzing_items_from_eviction() -> None:
    base_time = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    manager = StorageManager(settings=_make_settings(STORAGE_MAX_ITEMS=2))

    active = _make_resource(
        "res-analyzing",
        run_id="r-active",
        status=ResourceAnalysisStatus.ANALYZING,
        ttl_sec=10,
        now=base_time,
    )
    idle = _make_resource("res-idle", run_id="r-idle", now=base_time)
    newest = _make_resource("res-new", run_id="r-new", now=base_time)

    manager.register(active, now=base_time)
    manager.register(idle, now=base_time)
    # Even past TTL, ANALYZING entry must not be prematurely evicted
    manager.register(newest, now=base_time + timedelta(seconds=30))

    assert manager.get("res-analyzing") is not None
    assert manager.get("res-idle") is None
    assert manager.get("res-new") is not None


def test_storage_manager_missing_resource_raises_report_not_found() -> None:
    manager = StorageManager(settings=_make_settings())
    with pytest.raises(ReportNotFoundError):
        manager.update_analysis("unknown-id", status=ResourceAnalysisStatus.COMPLETED)
    with pytest.raises(ReportNotFoundError):
        manager.release_dataset("unknown-id")


def test_storage_manager_thread_safety() -> None:
    manager = StorageManager(settings=_make_settings(STORAGE_MAX_ITEMS=200))

    def _worker(idx: int) -> str:
        rid = f"item-{idx}"
        manager.register(_make_resource(rid, run_id=f"run-{idx % 5}"))
        return rid

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(_worker, range(60)))

    assert manager.count == 60
    assert len(manager.list_resources()) == 60
    for rid in ids:
        assert manager.get(rid) is not None
