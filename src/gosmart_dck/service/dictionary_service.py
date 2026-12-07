"""GoSmart Dictionary Service HTTP client, versioned cache, and offline mock client."""

from collections.abc import Mapping
from threading import RLock
from typing import Final

import httpx

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.logging import get_logger
from gosmart_dck.core.phi import normalize_dicom_tag
from gosmart_dck.model.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    DictionaryServiceStatus,
    ElementDictionaryEntry,
    ElementRequirementSpec,
)
from gosmart_dck.service.dictionary_protocol import DictionaryClient

logger = get_logger(__name__)

_API_KEY_PREFIX: Final[str] = "gs_dict_"


class HttpDictionaryClient:
    """HTTP adapter for the GoSmart Dictionary Service REST API using httpx (REQ-INT-003, REQ-SEC-005)."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._base_url = self._settings.DICTIONARY_BASE_URL.rstrip("/")
        self._timeout_sec = self._settings.DICTIONARY_TIMEOUT_SEC
        self._max_retries = self._settings.DICTIONARY_MAX_RETRIES
        self._http_client = http_client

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

    def get_health(self) -> DictionaryServiceStatus:
        """Query the GoSmart Dictionary Service health and active standard version endpoint."""
        raise NotImplementedError("HttpDictionaryClient.get_health is not yet implemented.")

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Fetch CIOD, Module, and Functional Group Macro specifications for a SOP Class UID."""
        raise NotImplementedError("HttpDictionaryClient.get_ciod_specification is not yet implemented.")

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Fetch element requirement specifications for a Module or Macro container."""
        raise NotImplementedError("HttpDictionaryClient.get_container_elements is not yet implemented.")

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Fetch normative PS3.6 and PS3.15 dictionary metadata for a DICOM tag."""
        raise NotImplementedError("HttpDictionaryClient.get_element_dictionary_entry is not yet implemented.")

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Fetch coded concepts and extensibility for a DICOM Context Group (CID)."""
        raise NotImplementedError("HttpDictionaryClient.get_context_group is not yet implemented.")


class InMemoryDictionaryCache:
    """Thread-safe version-keyed LRU + TTL cache wrapping a DictionaryClient (REQ-PERF-002)."""

    def __init__(
        self,
        delegate: DictionaryClient,
        *,
        max_size: int = 2048,
        ttl_sec: int = 3600,
    ) -> None:
        self._delegate = delegate
        self._max_size = max_size
        self._ttl_sec = ttl_sec
        self._lock = RLock()

    def clear(self) -> None:
        """Clear all cached entries."""
        raise NotImplementedError("InMemoryDictionaryCache.clear is not yet implemented.")

    def get_health(self) -> DictionaryServiceStatus:
        """Return cached or freshly fetched Dictionary Service health status."""
        raise NotImplementedError("InMemoryDictionaryCache.get_health is not yet implemented.")

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Return cached or delegated CIOD specification."""
        raise NotImplementedError("InMemoryDictionaryCache.get_ciod_specification is not yet implemented.")

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Return cached or delegated container element requirements."""
        raise NotImplementedError("InMemoryDictionaryCache.get_container_elements is not yet implemented.")

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Return cached or delegated element dictionary entry."""
        raise NotImplementedError("InMemoryDictionaryCache.get_element_dictionary_entry is not yet implemented.")

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Return cached or delegated Context Group specification."""
        raise NotImplementedError("InMemoryDictionaryCache.get_context_group is not yet implemented.")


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
        self._container_elements = dict(container_elements or {})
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
        return self._container_elements.get(container_id, ())

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Return seeded dictionary metadata for tag (normalized to 8 uppercase hex chars)."""
        return self._elements.get(normalize_dicom_tag(tag))

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Return seeded Context Group specification for cid."""
        return self._context_groups.get(cid.strip())
