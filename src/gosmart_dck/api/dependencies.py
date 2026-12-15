"""FastAPI dependency providers for settings, StorageManager, DicomIngestService, and ComplianceValidator."""

from typing import cast

from fastapi import Request

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.ingest_service import DicomIngestService
from gosmart_dck.service.path_sandbox_service import PathSandboxService
from gosmart_dck.service.storage_manager import StorageManager


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached to FastAPI app.state, falling back to cached defaults."""
    state_settings = getattr(request.app.state, "settings", None)
    if isinstance(state_settings, Settings):
        return state_settings
    return get_settings()


def get_storage_manager(request: Request) -> StorageManager:
    """Return the process/app StorageManager instance from FastAPI app.state."""
    manager = getattr(request.app.state, "storage_manager", None)
    if isinstance(manager, StorageManager):
        return manager
    settings = get_app_settings(request)
    created = StorageManager(settings=settings)
    request.app.state.storage_manager = created
    return created


def get_ingest_service(request: Request) -> DicomIngestService:
    """Return the configured DicomIngestService instance from FastAPI app.state."""
    service = getattr(request.app.state, "ingest_service", None)
    if isinstance(service, DicomIngestService):
        return cast(DicomIngestService, service)
    settings = get_app_settings(request)
    storage_manager = get_storage_manager(request)
    sandbox_service = PathSandboxService(settings=settings)
    created = DicomIngestService(
        settings=settings,
        storage_manager=storage_manager,
        sandbox_service=sandbox_service,
    )
    request.app.state.ingest_service = created
    return created


def get_compliance_validator(request: Request) -> ComplianceValidator:
    """Return the configured 4-stage ComplianceValidator instance from FastAPI app.state."""
    validator = getattr(request.app.state, "compliance_validator", None)
    if isinstance(validator, ComplianceValidator):
        return validator
    settings = get_app_settings(request)
    created = ComplianceValidator(settings=settings)
    request.app.state.compliance_validator = created
    return created
