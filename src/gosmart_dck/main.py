"""Application entry point for GoSmart DICOM Compliance Kit (gosmart-dck)."""

from fastapi import FastAPI

from gosmart_dck import __version__

app = FastAPI(
    title="GoSmart DICOM Compliance Kit",
    version=__version__,
)


@app.get("/health")
async def health() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok", "service": "gosmart-dck", "version": __version__}
