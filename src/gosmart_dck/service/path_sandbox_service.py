"""Filesystem path-traversal sandboxing and upload ceiling enforcement service (REQ-SEC-002)."""

from pathlib import Path

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.logging import get_logger

logger = get_logger(__name__)


class PathSandboxService:
    """Canonicalizes and validates local input paths against GOSMART_DCK_ALLOWED_INPUT_DIRS."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def validate_file_path(self, raw_path: str | Path) -> Path:
        """Validate that raw_path is a local existing file resolving inside allowed input roots."""
        raise NotImplementedError("PathSandboxService.validate_file_path is not yet implemented.")

    def validate_directory_path(self, raw_path: str | Path) -> Path:
        """Validate that raw_path is a local existing directory resolving inside allowed input roots."""
        raise NotImplementedError("PathSandboxService.validate_directory_path is not yet implemented.")

    def enforce_upload_size(self, byte_size: int) -> None:
        """Raise UploadLimitExceededError when byte_size exceeds GOSMART_DCK_MAX_UPLOAD_MB."""
        raise NotImplementedError("PathSandboxService.enforce_upload_size is not yet implemented.")
