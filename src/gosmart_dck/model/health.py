"""Immutable health check response DTOs aligned with GoSmart Graphite conventions."""

from pydantic import BaseModel, ConfigDict, Field


class ServiceHealth(BaseModel):
    """Health status for an individual dependency or subsystem."""

    model_config = ConfigDict(frozen=True)

    name: str
    status: str = Field(description="HEALTHY, DEGRADED, or UNHEALTHY")
    detail: str | None = None


class HealthResponse(BaseModel):
    """Top-level health response for GET /health."""

    model_config = ConfigDict(frozen=True)

    status: str = Field(description="Overall status: HEALTHY, DEGRADED, or UNHEALTHY")
    service: str = Field(default="gosmart-dck")
    version: str
    non_clinical_dev_tool: bool = Field(
        default=True,
        description="Indicates this service is strictly a development/QA tool not intended for clinical production.",
    )
    services: tuple[ServiceHealth, ...] = ()
