"""Application entry point for GoSmart DICOM Compliance Kit (gosmart-dck)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from gosmart_dck.api.validate import router as validate_router
from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.disclaimers import STARTUP_DISCLAIMER_BANNER
from gosmart_dck.core.logging import get_logger
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.dictionary_protocol import DictionaryClient
from gosmart_dck.service.ingest_service import DicomIngestService
from gosmart_dck.service.path_sandbox_service import PathSandboxService
from gosmart_dck.service.storage_manager import StorageManager

logger = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    storage_manager: StorageManager | None = None,
    *,
    dictionary_client: DictionaryClient | None = None,
    compliance_validator: ComplianceValidator | None = None,
    http_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Construct and wire the FastAPI application instance with ephemeral StorageManager and ComplianceValidator."""
    cfg = settings or get_settings()
    manager = storage_manager or StorageManager(settings=cfg)
    sandbox = PathSandboxService(settings=cfg)
    ingest_service = DicomIngestService(
        settings=cfg,
        storage_manager=manager,
        sandbox_service=sandbox,
        http_transport=http_transport,
    )
    validator = compliance_validator or ComplianceValidator(
        dictionary_client=dictionary_client,
        settings=cfg,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.warning(
            "gosmart_dck_startup_disclaimer",
            disclaimer=STARTUP_DISCLAIMER_BANNER,
            host=cfg.HOST,
            port=cfg.PORT,
        )
        yield

    application = FastAPI(
        title=cfg.APP_NAME,
        version=cfg.APP_VERSION,
        description=STARTUP_DISCLAIMER_BANNER,
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.storage_manager = manager
    application.state.sandbox_service = sandbox
    application.state.ingest_service = ingest_service
    application.state.compliance_validator = validator

    @application.get("/health", tags=["health"])
    async def health() -> dict[str, str | bool]:
        """Return service health status and non-clinical development posture flag."""
        return {
            "status": "ok",
            "service": "gosmart-dck",
            "version": cfg.APP_VERSION,
            "non_clinical_dev_tool": True,
        }

    application.include_router(validate_router, prefix=cfg.API_V1_PREFIX)
    return application


app = create_app()
