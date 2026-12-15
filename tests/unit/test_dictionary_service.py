"""Unit tests for HttpDictionaryClient and InMemoryDictionaryCache (REQ-INT-003, REQ-PERF-002)."""

import threading
from typing import Any

import httpx
import pytest
from models.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from pydantic import SecretStr

from gosmart_dck.core.config import Settings
from gosmart_dck.core.exceptions import DictionaryServiceError
from gosmart_dck.service.dictionary_service import (
    HttpDictionaryClient,
    InMemoryDictionaryCache,
    MockDictionaryClient,
)


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_http_dictionary_client_endpoints_404s_and_retries() -> None:
    attempts = {"ciod": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-API-Key") == "gs_dict_unit_secret"
        path = request.url.path
        if path == "/api/v1/dicom/health":
            return httpx.Response(200, json={"available": True, "dictionary_version": "2026b"})
        if path == "/api/v1/dicom/ciods/1.2.840.10008.5.1.4.1.1.2":
            attempts["ciod"] += 1
            if attempts["ciod"] == 1:
                return httpx.Response(503, json={"detail": "temporarily unavailable"})
            return httpx.Response(
                200,
                json={
                    "sop_class_uid": "1.2.840.10008.5.1.4.1.1.2",
                    "ciod_id": "ct-image",
                    "ciod_name": "CT Image",
                    "is_retired": False,
                    "modules": [],
                    "func_group_macros": [],
                },
            )
        if path == "/api/v1/dicom/containers/patient/elements":
            return httpx.Response(
                200,
                json=[
                    {
                        "path": "patient:00100010",
                        "tag": "00100010",
                        "requirement_type": "2",
                        "keyword": "PatientName",
                    }
                ],
            )
        if path == "/api/v1/dicom/elements/00100010":
            return httpx.Response(
                200,
                json={
                    "tag": "00100010",
                    "keyword": "PatientName",
                    "allowed_vrs": ["PN"],
                    "vm_spec": "1",
                    "ps315_confidentiality_basic": True,
                },
            )
        if path == "/api/v1/dicom/context-groups/CID 29":
            return httpx.Response(
                200,
                json={
                    "cid": "29",
                    "name": "Acquisition Modality",
                    "is_extensible": True,
                    "concepts": [["DCM", "CT"]],
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    settings = _make_settings(
        DICTIONARY_BASE_URL="https://ds.internal.test",
        DICTIONARY_API_KEY=SecretStr("gs_dict_unit_secret"),
        DICTIONARY_MAX_RETRIES=2,
    )
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = HttpDictionaryClient(settings=settings, http_client=http_client, sleep_fn=sleeps.append)

    health = client.get_health()
    assert health.available is True
    assert health.dictionary_version == "2026b"

    ciod = client.get_ciod_specification("1.2.840.10008.5.1.4.1.1.2")
    assert ciod is not None
    assert ciod.ciod_id == "ct-image"
    assert attempts["ciod"] == 2
    assert len(sleeps) == 1

    assert client.get_ciod_specification("1.2.840.99999.0") is None
    assert len(client.get_container_elements("patient")) == 1
    assert client.get_container_elements("nonexistent") == ()

    entry = client.get_element_dictionary_entry("(0010,0010)")
    assert entry is not None and entry.keyword == "PatientName"
    assert client.get_element_dictionary_entry("99999999") is None

    cid = client.get_context_group("CID 29")
    assert cid is not None and ("DCM", "CT") in cid.concepts
    assert client.get_context_group("CID 999999") is None


def test_http_dictionary_client_raises_on_persistent_outage() -> None:
    def failing_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="Bad Gateway")

    settings = _make_settings(DICTIONARY_MAX_RETRIES=1)
    client = HttpDictionaryClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(failing_handler)),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(DictionaryServiceError):
        client.get_health()


def test_in_memory_dictionary_cache_lru_ttl_and_thread_safety() -> None:
    clock = [100.0]
    calls = {"ciod": 0, "elem": 0}

    base_mock = MockDictionaryClient(
        dictionary_version="2026a",
        ciods={
            "1.2.3": CiodSpecification(
                sop_class_uid="1.2.3",
                ciod_id="test-ciod",
                ciod_name="Test CIOD",
                modules=(
                    ModuleUsageSpec(
                        module_id="patient",
                        module_name="Patient",
                        information_entity="Patient",
                        usage=resolve_module_usage("M"),
                    ),
                ),
            )
        },
        container_elements={
            "patient": (ElementRequirementSpec(path="patient:00100010", tag="00100010", requirement_type="2"),)
        },
        elements={
            "00100010": ElementDictionaryEntry(tag="00100010", keyword="PatientName", allowed_vrs=("PN",), vm_spec="1"),
            "00100020": ElementDictionaryEntry(tag="00100020", keyword="PatientID", allowed_vrs=("LO",), vm_spec="1"),
            "00080060": ElementDictionaryEntry(tag="00080060", keyword="Modality", allowed_vrs=("CS",), vm_spec="1"),
        },
        context_groups={
            "29": ContextGroupSpecification(cid="29", name="Modality", concepts=frozenset({("DCM", "CT")}))
        },
    )

    class CountingDelegate(MockDictionaryClient):
        def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
            calls["ciod"] += 1
            return base_mock.get_ciod_specification(sop_class_uid)

        def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
            calls["elem"] += 1
            return base_mock.get_element_dictionary_entry(tag)

    delegate = CountingDelegate(dictionary_version="2026a")
    cache = InMemoryDictionaryCache(delegate, max_size=2, ttl_sec=30, clock=lambda: clock[0])

    assert cache.get_ciod_specification("1.2.3") is not None
    assert cache.get_ciod_specification("1.2.3") is not None
    assert calls["ciod"] == 1

    # Advance past TTL -> reloads from delegate
    clock[0] += 35.0
    assert cache.get_ciod_specification("1.2.3") is not None
    assert calls["ciod"] == 2

    # LRU max_size=2 eviction check
    cache.clear()
    calls["elem"] = 0
    cache.get_element_dictionary_entry("00100010")
    cache.get_element_dictionary_entry("00100020")
    cache.get_element_dictionary_entry("00080060")  # evicts 00100010
    cache.get_element_dictionary_entry("00100020")  # hit
    cache.get_element_dictionary_entry("00100010")  # miss -> reload
    assert calls["elem"] == 4

    # Concurrent reads
    errors: list[Exception] = []

    def worker() -> None:
        try:
            for _ in range(25):
                cache.get_element_dictionary_entry("00100020")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
