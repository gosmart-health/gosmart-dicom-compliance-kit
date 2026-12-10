"""Thread-safe ephemeral storage manager for ingested DICOM datasets and inline CSV results."""

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import ReportNotFoundError
from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.storage import (
    CsvReportStreams,
    ResourceAnalysisStatus,
    RunOverallStatus,
    TrackedValidationResource,
    ValidateRunResponse,
)

logger = get_logger(__name__)

_BYTES_PER_MIB = 1024 * 1024


class StorageManager:
    """Manages lifecycle, TTL auto-purging, and memory ceilings for in-memory Datasets and CSV streams."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._lock = RLock()
        self._resources: OrderedDict[str, TrackedValidationResource] = OrderedDict()
        self._runs: dict[str, tuple[str, ...]] = {}

    @property
    def max_items(self) -> int:
        """Return configured maximum number of tracked resource entries."""
        return self._settings.STORAGE_MAX_ITEMS

    @property
    def max_memory_bytes(self) -> int:
        """Return configured maximum aggregate memory footprint in bytes."""
        return self._settings.STORAGE_MAX_MEMORY_MB * _BYTES_PER_MIB

    @property
    def count(self) -> int:
        """Return the current count of tracked resources."""
        with self._lock:
            return len(self._resources)

    @property
    def total_memory_bytes(self) -> int:
        """Return estimated active memory bytes across all tracked resources."""
        with self._lock:
            return self._compute_memory_bytes_unlocked()

    def _compute_memory_bytes_unlocked(self) -> int:
        return sum(item.estimated_memory_bytes() for item in self._resources.values())

    def _remove_resource_unlocked(self, resource_id: str) -> bool:
        removed = self._resources.pop(resource_id, None)
        if removed is None:
            return False
        existing_run_ids = self._runs.get(removed.run_id)
        if existing_run_ids is not None:
            remaining = tuple(rid for rid in existing_run_ids if rid != resource_id)
            if remaining:
                self._runs[removed.run_id] = remaining
            else:
                self._runs.pop(removed.run_id, None)
        return True

    def _enforce_capacity_unlocked(self, protected_ids: frozenset[str] = frozenset()) -> int:
        evicted = 0
        while len(self._resources) > self.max_items or self._compute_memory_bytes_unlocked() > self.max_memory_bytes:
            candidate_id: str | None = None
            for rid, entry in self._resources.items():
                if rid not in protected_ids and entry.is_evictable:
                    candidate_id = rid
                    break
            if candidate_id is None:
                break
            if self._remove_resource_unlocked(candidate_id):
                evicted += 1
        if evicted > 0:
            logger.info("storage_manager_capacity_evicted", evicted_count=evicted, remaining_count=len(self._resources))
        return evicted

    def purge_expired(self, now: datetime | None = None) -> int:
        """Purge all evictable entries whose expires_at timestamp has passed."""
        reference_now = now or datetime.now(UTC)
        with self._lock:
            expired_ids = [
                rid
                for rid, entry in self._resources.items()
                if entry.expires_at <= reference_now and entry.is_evictable
            ]
            for rid in expired_ids:
                self._remove_resource_unlocked(rid)
            if expired_ids:
                logger.info(
                    "storage_manager_expired_purged",
                    purged_count=len(expired_ids),
                    remaining_count=len(self._resources),
                )
            return len(expired_ids)

    def register(
        self,
        resource: TrackedValidationResource,
        *,
        now: datetime | None = None,
    ) -> TrackedValidationResource:
        """Register a single TrackedValidationResource and enforce TTL and capacity bounds."""
        with self._lock:
            self.purge_expired(now=now)
            self._resources[resource.resource_id] = resource
            self._resources.move_to_end(resource.resource_id)
            run_ids = self._runs.get(resource.run_id, ())
            if resource.resource_id not in run_ids:
                self._runs[resource.run_id] = (*run_ids, resource.resource_id)
            self._enforce_capacity_unlocked(protected_ids=frozenset({resource.resource_id}))
            return resource

    def register_batch(
        self,
        resources: Sequence[TrackedValidationResource],
        *,
        now: datetime | None = None,
    ) -> tuple[TrackedValidationResource, ...]:
        """Register a batch of resources atomically while evicting older runs if capacity is exceeded."""
        if not resources:
            return ()
        with self._lock:
            self.purge_expired(now=now)
            protected = frozenset(item.resource_id for item in resources)
            for resource in resources:
                self._resources[resource.resource_id] = resource
                self._resources.move_to_end(resource.resource_id)
                run_ids = self._runs.get(resource.run_id, ())
                if resource.resource_id not in run_ids:
                    self._runs[resource.run_id] = (*run_ids, resource.resource_id)
            self._enforce_capacity_unlocked(protected_ids=protected)
            return tuple(resources)

    def get(self, resource_id: str) -> TrackedValidationResource | None:
        """Return the immutable TrackedValidationResource for resource_id, or None if absent."""
        with self._lock:
            return self._resources.get(resource_id)

    def get_run(self, run_id: str) -> tuple[TrackedValidationResource, ...]:
        """Return all tracked resources associated with run_id in submission order."""
        with self._lock:
            resource_ids = self._runs.get(run_id, ())
            return tuple(self._resources[rid] for rid in resource_ids if rid in self._resources)

    def list_resources(self) -> tuple[TrackedValidationResource, ...]:
        """Return an immutable snapshot of all tracked resources."""
        with self._lock:
            return tuple(self._resources.values())

    def update_analysis(
        self,
        resource_id: str,
        *,
        status: ResourceAnalysisStatus,
        message: str | None = None,
        warnings: tuple[str, ...] | None = None,
        csv_streams: CsvReportStreams | None = None,
        release_dataset: bool = False,
        now: datetime | None = None,
    ) -> TrackedValidationResource:
        """Atomically update analysis status, diagnostics, and inline CSV streams for resource_id."""
        timestamp = now or datetime.now(UTC)
        with self._lock:
            existing = self._resources.get(resource_id)
            if existing is None:
                raise ReportNotFoundError(f"Tracked validation resource '{resource_id}' was not found or has expired.")
            updated = replace(
                existing,
                status=status,
                message=message if message is not None else existing.message,
                warnings=warnings if warnings is not None else existing.warnings,
                csv_streams=csv_streams if csv_streams is not None else existing.csv_streams,
                dataset=None if release_dataset else existing.dataset,
                updated_at=timestamp,
            )
            self._resources[resource_id] = updated
            self._enforce_capacity_unlocked(protected_ids=frozenset({resource_id}))
            return updated

    def release_dataset(
        self,
        resource_id: str,
        *,
        now: datetime | None = None,
    ) -> TrackedValidationResource:
        """Release the in-memory pydicom Dataset pointer while retaining status and inline CSV streams."""
        timestamp = now or datetime.now(UTC)
        with self._lock:
            existing = self._resources.get(resource_id)
            if existing is None:
                raise ReportNotFoundError(f"Tracked validation resource '{resource_id}' was not found or has expired.")
            updated = replace(existing, dataset=None, updated_at=timestamp)
            self._resources[resource_id] = updated
            return updated

    def delete_run(self, run_id: str) -> int:
        """Purge all tracked datasets and inline CSV streams for run_id; return count removed."""
        with self._lock:
            resource_ids = self._runs.pop(run_id, ())
            removed_count = 0
            for rid in resource_ids:
                if self._resources.pop(rid, None) is not None:
                    removed_count += 1
            if removed_count > 0:
                logger.info("storage_manager_run_deleted", run_id=run_id, removed_count=removed_count)
            return removed_count

    def build_run_response(self, run_id: str) -> ValidateRunResponse | None:
        """Assemble a ValidateRunResponse snapshot for run_id, or None if run_id is unknown."""
        items = self.get_run(run_id)
        if not items:
            return None

        total = len(items)
        failed_count = sum(1 for item in items if item.status == ResourceAnalysisStatus.FAILED)
        succeeded_count = total - failed_count
        statuses = {item.status for item in items}

        if ResourceAnalysisStatus.ANALYZING in statuses:
            overall_status = RunOverallStatus.ANALYZING
        elif failed_count == total:
            overall_status = RunOverallStatus.FAILED
        elif failed_count > 0:
            overall_status = RunOverallStatus.PARTIAL_FAILURE
        elif statuses == {ResourceAnalysisStatus.COMPLETED}:
            overall_status = RunOverallStatus.COMPLETED
        elif statuses == {ResourceAnalysisStatus.PURGED}:
            overall_status = RunOverallStatus.PURGED
        else:
            overall_status = RunOverallStatus.INGESTED

        warning_items = sum(1 for item in items if item.warnings)
        message = f"Processed {total} item(s): {succeeded_count} succeeded, {failed_count} failed"
        if warning_items > 0:
            message += f" ({warning_items} with warnings)."
        else:
            message += "."

        return ValidateRunResponse(
            run_id=run_id,
            status=overall_status,
            message=message,
            total_submitted=total,
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            results=tuple(item.to_result() for item in items),
        )
