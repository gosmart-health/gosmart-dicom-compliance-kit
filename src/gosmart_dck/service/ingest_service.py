"""Unified best-effort DICOM multipart stream and URI ingestion service."""

import struct
import warnings
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import pydicom
from pydicom.datadict import dictionary_has_tag
from pydicom.dataset import Dataset
from pydicom.errors import InvalidDicomError

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import (
    ComplianceKitError,
    DicomParseError,
    UploadLimitExceededError,
    UriDownloadError,
)
from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.storage import (
    CsvReportStreams,
    ResourceAnalysisStatus,
    ResourceSourceKind,
    TrackedValidationResource,
    ValidateRunResponse,
)
from gosmart_dck.model.validation import ValidationOptions
from gosmart_dck.service.path_sandbox_service import PathSandboxService
from gosmart_dck.service.storage_manager import StorageManager

logger = get_logger(__name__)

_CHUNK_SIZE_BYTES = 64 * 1024
_PART10_HEADER_LEN = 132
_PART10_MAGIC_OFFSET = 128
_DICM_MAGIC = b"DICM"

_PREAMBLE_MISSING_WARNING = (
    "DICOM Part-10 128-byte preamble or 'DICM' prefix is missing; parsed dataset in best-effort mode (force=True)."
)
_META_FALLBACK_WARNING = (
    "DICOM Part-10 File Meta Information header had framing anomalies; recovered dataset in best-effort mode."
)


class DicomIngestService:
    """Ingests multipart streams, sandboxed local file URIs/paths, and remote HTTP(S) URIs into StorageManager."""

    def __init__(
        self,
        settings: Settings | None = None,
        storage_manager: StorageManager | None = None,
        sandbox_service: PathSandboxService | None = None,
        *,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._storage_manager = storage_manager or StorageManager(settings=self._settings)
        self._sandbox_service = sandbox_service or PathSandboxService(settings=self._settings)
        self._http_transport = http_transport

    @property
    def storage_manager(self) -> StorageManager:
        """Return the backing StorageManager instance."""
        return self._storage_manager

    def ingest(
        self,
        *,
        upload_streams: Sequence[tuple[str, BinaryIO]] = (),
        uris: Sequence[str] = (),
        options: ValidationOptions | None = None,
    ) -> ValidateRunResponse:
        """Ingest any combination of multipart file streams and URIs under a single validation run_id.

        Operates in resilient best-effort mode: individual item errors produce FAILED entries
        in StorageManager without halting sibling items in the same request.
        """
        effective_options = options or ValidationOptions(redact_phi=self._settings.REDACT_PHI)
        run_id = (effective_options.run_id or "").strip() or uuid4().hex
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._settings.STORAGE_TTL_SEC)

        tracked_items: list[TrackedValidationResource] = []

        for raw_filename, stream in upload_streams:
            label = self._sanitize_filename_label(raw_filename)
            tracked_items.append(
                self._ingest_single_stream(
                    run_id=run_id,
                    source_label=label,
                    stream=stream,
                    now=now,
                    expires_at=expires_at,
                )
            )

        for raw_uri in uris:
            tracked_items.append(
                self._ingest_single_uri(
                    run_id=run_id,
                    raw_uri=raw_uri,
                    now=now,
                    expires_at=expires_at,
                )
            )

        self._storage_manager.register_batch(tracked_items, now=now)
        response = self._storage_manager.build_run_response(run_id)
        if response is None:  # pragma: no cover - defensive guard when empty inputs bypass router validation
            raise ValueError("At least one upload stream or URI must be provided.")

        logger.info(
            "dicom_ingest_completed",
            run_id=run_id,
            total_submitted=response.total_submitted,
            succeeded_count=response.succeeded_count,
            failed_count=response.failed_count,
        )
        return response

    def _ingest_single_stream(
        self,
        *,
        run_id: str,
        source_label: str,
        stream: BinaryIO,
        now: datetime,
        expires_at: datetime,
    ) -> TrackedValidationResource:
        resource_id = uuid4().hex
        try:
            payload = self._read_stream_bounded(stream)
            return self._parse_payload_to_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=ResourceSourceKind.MULTIPART,
                source_label=source_label,
                payload=payload,
                now=now,
                expires_at=expires_at,
            )
        except ComplianceKitError as exc:
            return self._build_failed_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=ResourceSourceKind.MULTIPART,
                source_label=source_label,
                message=str(exc),
                now=now,
                expires_at=expires_at,
            )
        except OSError as exc:
            return self._build_failed_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=ResourceSourceKind.MULTIPART,
                source_label=source_label,
                message=f"Failed reading uploaded stream: {exc.__class__.__name__}.",
                now=now,
                expires_at=expires_at,
            )

    def _ingest_single_uri(
        self,
        *,
        run_id: str,
        raw_uri: str,
        now: datetime,
        expires_at: datetime,
    ) -> TrackedValidationResource:
        resource_id = uuid4().hex
        stripped = raw_uri.strip()
        source_kind = self._classify_uri_kind(stripped)
        source_label = self._sanitize_uri_label(stripped, source_kind)

        if not stripped:
            return self._build_failed_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=source_kind,
                source_label="empty-uri",
                message="URI entry must not be empty.",
                now=now,
                expires_at=expires_at,
            )

        try:
            if source_kind == ResourceSourceKind.REMOTE_URI:
                payload = self._download_remote_uri_bounded(stripped)
            else:
                payload = self._read_local_uri_bounded(stripped)

            return self._parse_payload_to_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=source_kind,
                source_label=source_label,
                payload=payload,
                now=now,
                expires_at=expires_at,
            )
        except ComplianceKitError as exc:
            return self._build_failed_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=source_kind,
                source_label=source_label,
                message=str(exc),
                now=now,
                expires_at=expires_at,
            )
        except OSError as exc:
            return self._build_failed_resource(
                resource_id=resource_id,
                run_id=run_id,
                source_kind=source_kind,
                source_label=source_label,
                message=f"I/O failure while reading source: {exc.__class__.__name__}.",
                now=now,
                expires_at=expires_at,
            )

    def _read_stream_bounded(self, stream: BinaryIO) -> bytes:
        max_bytes = self._sandbox_service.max_upload_bytes
        buffer = bytearray()
        while True:
            chunk = stream.read(_CHUNK_SIZE_BYTES)
            if not chunk:
                break
            buffer.extend(chunk)
            if len(buffer) > max_bytes:
                raise UploadLimitExceededError(
                    f"Uploaded stream exceeds maximum limit of {self._settings.MAX_UPLOAD_MB} MiB."
                )
        return bytes(buffer)

    def _read_local_uri_bounded(self, raw_uri: str) -> bytes:
        resolved_path = self._sandbox_service.validate_file_path(raw_uri)
        with resolved_path.open("rb") as file_obj:
            return self._read_stream_bounded(file_obj)

    def _validate_remote_host(self, url_text: str) -> None:
        parsed = urlparse(url_text)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise UriDownloadError(f"Unsupported remote URI scheme '{scheme}://'.")
        if not self._settings.ALLOW_REMOTE_URIS:
            raise UriDownloadError(
                "Remote HTTP/HTTPS URI downloads are disabled (GOSMART_DCK_ALLOW_REMOTE_URIS=False)."
            )
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise UriDownloadError("Remote URI does not contain a valid hostname.")
        if self._settings.ALLOWED_REMOTE_HOSTS and hostname not in self._settings.ALLOWED_REMOTE_HOSTS:
            raise UriDownloadError(f"Remote URI host '{hostname}' is not in GOSMART_DCK_ALLOWED_REMOTE_HOSTS.")

    def _download_remote_uri_bounded(self, uri: str) -> bytes:
        self._validate_remote_host(uri)
        max_bytes = self._sandbox_service.max_upload_bytes

        try:
            with httpx.Client(
                timeout=self._settings.URI_FETCH_TIMEOUT_SEC,
                follow_redirects=True,
                transport=self._http_transport,
            ) as client:
                with client.stream("GET", uri) as response:
                    self._validate_remote_host(str(response.url))
                    if response.status_code >= 400:
                        raise UriDownloadError(f"Remote URI download failed with HTTP {response.status_code}.")

                    content_length = response.headers.get("Content-Length")
                    if content_length and content_length.isdigit():
                        self._sandbox_service.enforce_upload_size(int(content_length))

                    buffer = bytearray()
                    for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE_BYTES):
                        buffer.extend(chunk)
                        if len(buffer) > max_bytes:
                            raise UploadLimitExceededError(
                                f"Remote URI payload exceeds maximum limit of {self._settings.MAX_UPLOAD_MB} MiB."
                            )
                    return bytes(buffer)
        except UploadLimitExceededError, UriDownloadError:
            raise
        except httpx.TimeoutException as exc:
            raise UriDownloadError(
                f"Remote URI download timed out after {self._settings.URI_FETCH_TIMEOUT_SEC}s."
            ) from exc
        except httpx.HTTPError as exc:
            raise UriDownloadError(f"Remote URI transport error: {exc.__class__.__name__}.") from exc

    def _parse_payload_to_resource(
        self,
        *,
        resource_id: str,
        run_id: str,
        source_kind: ResourceSourceKind,
        source_label: str,
        payload: bytes,
        now: datetime,
        expires_at: datetime,
    ) -> TrackedValidationResource:
        byte_size = len(payload)
        if byte_size == 0:
            raise DicomParseError("DICOM payload is empty (0 bytes).")

        has_preamble = byte_size >= _PART10_HEADER_LEN
        has_dicm_magic = has_preamble and payload[_PART10_MAGIC_OFFSET : _PART10_MAGIC_OFFSET + 4] == _DICM_MAGIC

        item_warnings: list[str] = []
        dataset: Dataset

        if has_dicm_magic:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    dataset = pydicom.dcmread(BytesIO(payload), force=False)
            except InvalidDicomError, OSError, EOFError, ValueError, TypeError, struct.error:
                dataset = self._dcmread_best_effort(payload, require_known_tag=True)
                item_warnings.append(_META_FALLBACK_WARNING)
        else:
            dataset = self._dcmread_best_effort(payload, require_known_tag=True)
            item_warnings.append(_PREAMBLE_MISSING_WARNING)

        sop_class_uid = self._extract_uid(dataset, "SOPClassUID", meta_keyword="MediaStorageSOPClassUID")
        sop_instance_uid = self._extract_uid(dataset, "SOPInstanceUID", meta_keyword="MediaStorageSOPInstanceUID")
        series_instance_uid = self._extract_uid(dataset, "SeriesInstanceUID")
        transfer_syntax_uid = self._extract_meta_uid(dataset, "TransferSyntaxUID")

        if item_warnings:
            status_message = f"Dataset loaded into memory with {len(item_warnings)} structural warning(s)."
        else:
            status_message = "Dataset loaded into memory and ready for compliance analysis."

        return TrackedValidationResource(
            resource_id=resource_id,
            run_id=run_id,
            source_kind=source_kind,
            source_label=source_label,
            status=ResourceAnalysisStatus.INGESTED,
            message=status_message,
            warnings=tuple(item_warnings),
            byte_size=byte_size,
            dataset=dataset,
            has_preamble=has_preamble,
            has_dicm_magic=has_dicm_magic,
            sop_class_uid=sop_class_uid,
            sop_instance_uid=sop_instance_uid,
            series_instance_uid=series_instance_uid,
            transfer_syntax_uid=transfer_syntax_uid,
            csv_streams=CsvReportStreams(),
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )

    @staticmethod
    def _dcmread_best_effort(payload: bytes, *, require_known_tag: bool) -> Dataset:
        """Parse a stream with force=True while rejecting arbitrary non-DICOM binary garbage."""
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                dataset = pydicom.dcmread(BytesIO(payload), force=True)
                meta_elements = list(dataset.file_meta) if hasattr(dataset, "file_meta") and dataset.file_meta else []
                body_elements = list(dataset.iterall()) if len(dataset) > 0 else []
        except (InvalidDicomError, OSError, EOFError, ValueError, TypeError, struct.error) as exc:
            raise DicomParseError(
                f"Payload could not be parsed as a DICOM dataset ({exc.__class__.__name__})."
            ) from exc

        all_elements = meta_elements + body_elements

        if not all_elements:
            raise DicomParseError("Payload contains zero recognizable DICOM data elements.")

        if require_known_tag and not any(dictionary_has_tag(elem.tag) for elem in all_elements):
            raise DicomParseError("Payload lacks Part-10 'DICM' header and contains no standard DICOM tags.")

        return dataset

    @staticmethod
    def _build_failed_resource(
        *,
        resource_id: str,
        run_id: str,
        source_kind: ResourceSourceKind,
        source_label: str,
        message: str,
        now: datetime,
        expires_at: datetime,
    ) -> TrackedValidationResource:
        logger.warning(
            "dicom_ingest_item_failed",
            run_id=run_id,
            resource_id=resource_id,
            source_kind=source_kind.value,
            reason=message,
        )
        return TrackedValidationResource(
            resource_id=resource_id,
            run_id=run_id,
            source_kind=source_kind,
            source_label=source_label,
            status=ResourceAnalysisStatus.FAILED,
            message=message,
            warnings=(),
            byte_size=0,
            dataset=None,
            csv_streams=CsvReportStreams(),
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )

    @staticmethod
    def _classify_uri_kind(uri: str) -> ResourceSourceKind:
        lowered = uri.lower()
        if lowered.startswith(("http://", "https://")):
            return ResourceSourceKind.REMOTE_URI
        if "://" in lowered and not lowered.startswith("file://"):
            scheme = lowered.split("://", 1)[0]
            if scheme:
                return ResourceSourceKind.LOCAL_FILE
        return ResourceSourceKind.LOCAL_FILE

    @staticmethod
    def _sanitize_filename_label(raw_filename: str | None) -> str:
        if not raw_filename:
            return "upload.dcm"
        name = Path(raw_filename.replace("\\", "/")).name.strip()
        return name or "upload.dcm"

    @classmethod
    def _sanitize_uri_label(cls, uri: str, source_kind: ResourceSourceKind) -> str:
        if not uri:
            return "unknown"
        if source_kind == ResourceSourceKind.REMOTE_URI:
            parsed = urlparse(uri)
            host = parsed.hostname or "unknown-host"
            port_suffix = f":{parsed.port}" if parsed.port else ""
            safe_path = parsed.path or "/"
            return f"{parsed.scheme.lower()}://{host}{port_suffix}{safe_path}"
        if uri.lower().startswith("file:"):
            parsed = urlparse(uri)
            return cls._sanitize_filename_label(parsed.path or "local.dcm")
        if "://" in uri:
            scheme = uri.split("://", 1)[0].lower()
            tail = cls._sanitize_filename_label(uri.split("://", 1)[1])
            return f"{scheme}://{tail}"
        return cls._sanitize_filename_label(uri)

    @staticmethod
    def _clean_uid(raw_val: object) -> str:
        if raw_val is None:
            return ""
        cleaned = str(raw_val).replace("\x00", "").strip()
        return cleaned[:128]

    @classmethod
    def _extract_meta_uid(cls, dataset: Dataset, keyword: str) -> str:
        if hasattr(dataset, "file_meta") and dataset.file_meta is not None:
            return cls._clean_uid(dataset.file_meta.get(keyword))
        return ""

    @classmethod
    def _extract_uid(cls, dataset: Dataset, keyword: str, *, meta_keyword: str | None = None) -> str:
        primary = cls._clean_uid(dataset.get(keyword))
        if primary:
            return primary
        if meta_keyword:
            return cls._extract_meta_uid(dataset, meta_keyword)
        return ""
