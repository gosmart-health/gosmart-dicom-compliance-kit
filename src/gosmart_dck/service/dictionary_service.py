"""GoSmart Dictionary Service HTTP client, versioned cache, and offline mock client."""

import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from threading import RLock
from typing import Any, Final, TypeVar
from urllib.parse import quote

import httpx
from models.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    DictionaryServiceStatus,
    ElementDictionaryEntry,
    ElementRequirementSpec,
)
from pydantic import TypeAdapter, ValidationError

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import DictionaryServiceError
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import normalize_dicom_tag
from gosmart_dck.service.dictionary_protocol import DictionaryClient

logger = get_logger(__name__)

_API_KEY_PREFIX: Final[str] = "gs_dict_"
_DICOM_API_PREFIX: Final[str] = "/api/v1/dicom"
_RETRYABLE_STATUS_CODES: Final[frozenset[int]] = frozenset({502, 503, 504})
_ELEMENT_REQ_LIST_ADAPTER: Final[TypeAdapter[tuple[ElementRequirementSpec, ...]]] = TypeAdapter(
    tuple[ElementRequirementSpec, ...]
)
_T = TypeVar("_T")


class HttpDictionaryClient:
    """HTTP adapter for the GoSmart Dictionary Service REST API using httpx (REQ-INT-003, REQ-SEC-005)."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings or get_settings()
        self._base_url = self._settings.DICTIONARY_BASE_URL.rstrip("/")
        self._timeout_sec = self._settings.DICTIONARY_TIMEOUT_SEC
        self._max_retries = self._settings.DICTIONARY_MAX_RETRIES
        self._http_client = http_client
        self._owned_client: httpx.Client | None = None
        self._client_lock = RLock()
        self._sleep_fn = sleep_fn

    def _get_client(self) -> httpx.Client:
        if self._http_client is not None:
            return self._http_client
        with self._client_lock:
            if self._owned_client is None:
                self._owned_client = httpx.Client(
                    timeout=self._timeout_sec,
                    follow_redirects=True,
                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
                )
            return self._owned_client

    def close(self) -> None:
        """Close the internally owned httpx.Client pool if initialized."""
        with self._client_lock:
            if self._owned_client is not None:
                self._owned_client.close()
                self._owned_client = None

    def _build_auth_headers(self) -> dict[str, str]:
        """Build outbound authentication headers without logging raw SecretStr values."""
        api_key = self._settings.DICTIONARY_API_KEY
        if api_key is None:
            return {}
        raw_secret = api_key.get_secret_value().strip()
        if not raw_secret:
            return {}
        if raw_secret.startswith(_API_KEY_PREFIX):
            return {"X-API-Key": raw_secret}
        return {"Authorization": f"Bearer {raw_secret}"}

    def _request_json(self, relative_path: str, *, allow_not_found: bool = True) -> Any | None:
        """Execute a GET request with bounded exponential-backoff retries."""
        url = f"{self._base_url}{_DICOM_API_PREFIX}{relative_path}"
        headers = {"Accept": "application/json", **self._build_auth_headers()}
        last_error: Exception | None = None
        client = self._get_client()

        for attempt in range(self._max_retries + 1):
            try:
                response = client.get(url, headers=headers, timeout=self._timeout_sec)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < self._max_retries:
                    self._sleep_fn(0.1 * (2**attempt))
                    continue
                logger.warning(
                    "dictionary_service_transport_error",
                    path=relative_path,
                    attempts=attempt + 1,
                    error_type=type(exc).__name__,
                )
                raise DictionaryServiceError(
                    f"GoSmart Dictionary Service transport failure on '{relative_path}': {type(exc).__name__}."
                ) from exc

            if allow_not_found and response.status_code in (400, 404):
                return None

            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt < self._max_retries:
                    self._sleep_fn(0.1 * (2**attempt))
                    continue
                logger.warning(
                    "dictionary_service_transient_http_error",
                    path=relative_path,
                    status_code=response.status_code,
                    attempts=attempt + 1,
                )
                raise DictionaryServiceError(
                    f"GoSmart Dictionary Service returned HTTP {response.status_code} for '{relative_path}'."
                )

            if response.status_code >= 400:
                logger.warning(
                    "dictionary_service_http_error",
                    path=relative_path,
                    status_code=response.status_code,
                )
                raise DictionaryServiceError(
                    f"GoSmart Dictionary Service returned HTTP {response.status_code} for '{relative_path}'."
                )

            try:
                return response.json()
            except ValueError as exc:
                raise DictionaryServiceError(
                    f"GoSmart Dictionary Service returned invalid JSON for '{relative_path}'."
                ) from exc

        raise DictionaryServiceError(f"GoSmart Dictionary Service unavailable for '{relative_path}'.") from last_error

    def get_health(self) -> DictionaryServiceStatus:
        """Query the GoSmart Dictionary Service health and active standard version endpoint."""
        payload = self._request_json("/health", allow_not_found=False)
        try:
            return DictionaryServiceStatus.model_validate(payload)
        except ValidationError as exc:
            raise DictionaryServiceError("Invalid health payload from GoSmart Dictionary Service.") from exc

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Fetch CIOD, Module, and Functional Group Macro specifications for a SOP Class UID."""
        cleaned = sop_class_uid.strip()
        if not cleaned:
            return None
        payload = self._request_json(f"/ciods/{quote(cleaned, safe='')}")
        if payload is None:
            return None
        try:
            return CiodSpecification.model_validate(payload)
        except ValidationError as exc:
            raise DictionaryServiceError(f"Invalid CIOD specification payload for SOPClassUID '{cleaned}'.") from exc

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Fetch element requirement specifications for a Module or Macro container."""
        cleaned = container_id.strip()
        if not cleaned:
            return ()
        payload = self._request_json(f"/containers/{quote(cleaned, safe='')}/elements")
        if payload is None:
            return ()
        try:
            return _ELEMENT_REQ_LIST_ADAPTER.validate_python(payload)
        except ValidationError as exc:
            raise DictionaryServiceError(f"Invalid container element payload for container '{cleaned}'.") from exc

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Fetch normative PS3.6 and PS3.15 dictionary metadata for a DICOM tag."""
        normalized = normalize_dicom_tag(tag)
        if not normalized:
            return None
        payload = self._request_json(f"/elements/{quote(normalized, safe='')}")
        if payload is None:
            return None
        try:
            return ElementDictionaryEntry.model_validate(payload)
        except ValidationError as exc:
            raise DictionaryServiceError(f"Invalid element dictionary payload for tag '{normalized}'.") from exc

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Fetch coded concepts and extensibility for a DICOM Context Group (CID)."""
        cleaned = cid.strip()
        if not cleaned:
            return None
        payload = self._request_json(f"/context-groups/{quote(cleaned, safe='')}")
        if payload is None:
            return None
        try:
            return ContextGroupSpecification.model_validate(payload)
        except ValidationError as exc:
            raise DictionaryServiceError(f"Invalid Context Group payload for CID '{cleaned}'.") from exc


class InMemoryDictionaryCache:
    """Thread-safe version-keyed LRU + TTL cache wrapping a DictionaryClient (REQ-PERF-002)."""

    def __init__(
        self,
        delegate: DictionaryClient,
        *,
        max_size: int = 2048,
        ttl_sec: int = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._delegate = delegate
        self._max_size = max(1, max_size)
        self._ttl_sec = max(1, ttl_sec)
        self._clock = clock
        self._lock = RLock()
        self._health_entry: tuple[float, DictionaryServiceStatus] | None = None
        self._active_version: str = "unknown"
        self._entries: OrderedDict[tuple[str, str, str], tuple[float, Any]] = OrderedDict()

    def clear(self) -> None:
        """Clear all cached entries."""
        with self._lock:
            self._health_entry = None
            self._entries.clear()

    def _current_version(self) -> str:
        """Return cached active dictionary_version, refreshing via get_health() when expired."""
        now = self._clock()
        with self._lock:
            if self._health_entry is not None and self._health_entry[0] > now:
                return self._health_entry[1].dictionary_version
        try:
            status = self.get_health()
            return status.dictionary_version
        except DictionaryServiceError:
            with self._lock:
                return self._active_version

    def _get_or_load(self, method: str, key: str, loader: Callable[[], _T]) -> _T:
        version = self._current_version()
        cache_key = (version, method, key)
        now = self._clock()

        with self._lock:
            cached = self._entries.get(cache_key)
            if cached is not None:
                expires_at, value = cached
                if expires_at > now:
                    self._entries.move_to_end(cache_key)
                    return value
                del self._entries[cache_key]

        loaded = loader()
        expires_at = self._clock() + float(self._ttl_sec)
        with self._lock:
            self._entries[cache_key] = (expires_at, loaded)
            self._entries.move_to_end(cache_key)
            while len(self._entries) > self._max_size:
                self._entries.popitem(last=False)
        return loaded

    def get_health(self) -> DictionaryServiceStatus:
        """Return cached or freshly fetched Dictionary Service health status."""
        now = self._clock()
        with self._lock:
            if self._health_entry is not None and self._health_entry[0] > now:
                return self._health_entry[1]

        status = self._delegate.get_health()
        expires_at = self._clock() + float(self._ttl_sec)
        with self._lock:
            self._health_entry = (expires_at, status)
            self._active_version = status.dictionary_version
        return status

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Return cached or delegated CIOD specification."""
        cleaned = sop_class_uid.strip()
        return self._get_or_load("ciod", cleaned, lambda: self._delegate.get_ciod_specification(cleaned))

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Return cached or delegated container element requirements."""
        cleaned = container_id.strip().lower()
        return self._get_or_load(
            "container",
            cleaned,
            lambda: self._delegate.get_container_elements(container_id.strip()),
        )

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Return cached or delegated element dictionary entry."""
        normalized = normalize_dicom_tag(tag)
        return self._get_or_load("element", normalized, lambda: self._delegate.get_element_dictionary_entry(normalized))

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Return cached or delegated Context Group specification."""
        cleaned = cid.strip().upper()
        return self._get_or_load("cid", cleaned, lambda: self._delegate.get_context_group(cid.strip()))


class MockDictionaryClient:
    """Deterministic in-memory DictionaryClient for 100% offline unit tests (REQ-INT-003)."""

    def __init__(
        self,
        *,
        dictionary_version: str = "test-2026a",
        available: bool = True,
        ciods: Mapping[str, CiodSpecification] | None = None,
        container_elements: Mapping[str, tuple[ElementRequirementSpec, ...]] | None = None,
        elements: Mapping[str, ElementDictionaryEntry] | None = None,
        context_groups: Mapping[str, ContextGroupSpecification] | None = None,
    ) -> None:
        self._status = DictionaryServiceStatus(
            available=available,
            dictionary_version=dictionary_version,
            detail="mock-in-memory",
        )
        self._ciods = dict(ciods or {})
        self._container_elements = {k.strip().lower(): v for k, v in (container_elements or {}).items()}
        self._elements = {normalize_dicom_tag(tag): entry for tag, entry in (elements or {}).items()}
        self._context_groups = dict(context_groups or {})

    def get_health(self) -> DictionaryServiceStatus:
        """Return the configured mock Dictionary Service health status."""
        return self._status

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Return the seeded CIOD specification for sop_class_uid, or None if unknown."""
        return self._ciods.get(sop_class_uid.strip())

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Return seeded element requirements for container_id."""
        return self._container_elements.get(container_id.strip().lower(), ())

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Return seeded dictionary metadata for tag (normalized to 8 uppercase hex chars)."""
        return self._elements.get(normalize_dicom_tag(tag))

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Return seeded Context Group specification for cid."""
        cleaned = cid.strip()
        if cleaned in self._context_groups:
            return self._context_groups[cleaned]
        upper = cleaned.upper()
        for key, spec in self._context_groups.items():
            key_upper = key.strip().upper()
            if key_upper == upper or key_upper.removeprefix("CID").strip() == upper.removeprefix("CID").strip():
                return spec
        return None
