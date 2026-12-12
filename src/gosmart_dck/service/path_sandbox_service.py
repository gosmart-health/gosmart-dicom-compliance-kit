"""Filesystem path-traversal sandboxing and upload ceiling enforcement service (REQ-SEC-002)."""

from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.exceptions import PathSandboxError, UploadLimitExceededError
from gosmart_dck.core.logging import get_logger

logger = get_logger(__name__)

_BYTES_PER_MIB = 1024 * 1024


class PathSandboxService:
    """Canonicalizes and validates local input paths against GOSMART_DCK_ALLOWED_INPUT_DIRS."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def max_upload_bytes(self) -> int:
        """Return the configured per-item upload/download ceiling in bytes."""
        return self._settings.MAX_UPLOAD_MB * _BYTES_PER_MIB

    def _coerce_local_path(self, raw_path: str | Path) -> Path:
        """Normalize a bare filesystem path or local file:// URI into a Path candidate."""
        if isinstance(raw_path, Path):
            raw_str = str(raw_path)
            if not raw_str.strip() or "\x00" in raw_str:
                raise PathSandboxError("Local path must be a non-empty valid filesystem path.")
            return raw_path.expanduser()

        text = raw_path.strip()
        if not text or "\x00" in text:
            raise PathSandboxError("Local path must be a non-empty valid filesystem path.")

        if text.lower().startswith("file:"):
            parsed = urlparse(text)
            if parsed.netloc not in ("", "localhost"):
                raise PathSandboxError("Non-local file:// URI authority is not permitted.")
            if not parsed.path:
                raise PathSandboxError("file:// URI does not contain a local path.")
            return Path(url2pathname(unquote(parsed.path))).expanduser()

        if "://" in text:
            scheme = text.split("://", 1)[0].lower()
            raise PathSandboxError(f"URI scheme '{scheme}://' is not supported by local path sandbox.")

        return Path(text).expanduser()

    def _resolve_within_sandbox(self, candidate: Path) -> Path:
        """Resolve symlinks strictly and verify containment within ALLOWED_INPUT_DIRS."""
        allowed_roots = self._settings.resolved_allowed_input_dirs()
        if not allowed_roots:
            raise PathSandboxError("No local input directories are allowlisted in GOSMART_DCK_ALLOWED_INPUT_DIRS.")

        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError, RuntimeError) as exc:
            raise PathSandboxError("Requested local path does not exist or cannot be accessed.") from exc

        is_allowed = any(resolved == root or resolved.is_relative_to(root) for root in allowed_roots)
        if not is_allowed:
            raise PathSandboxError("Requested local path resolves outside GOSMART_DCK_ALLOWED_INPUT_DIRS.")

        return resolved

    def validate_file_path(self, raw_path: str | Path) -> Path:
        """Validate that raw_path is a local existing file resolving inside allowed input roots."""
        candidate = self._coerce_local_path(raw_path)
        resolved = self._resolve_within_sandbox(candidate)
        if not resolved.is_file():
            raise PathSandboxError("Requested local path is not a regular file.")
        self.enforce_upload_size(resolved.stat().st_size)
        return resolved

    def validate_directory_path(self, raw_path: str | Path) -> Path:
        """Validate that raw_path is a local existing directory resolving inside allowed input roots."""
        candidate = self._coerce_local_path(raw_path)
        resolved = self._resolve_within_sandbox(candidate)
        if not resolved.is_dir():
            raise PathSandboxError("Requested local path is not a directory.")
        return resolved

    def enforce_upload_size(self, byte_size: int) -> None:
        """Raise UploadLimitExceededError when byte_size exceeds GOSMART_DCK_MAX_UPLOAD_MB."""
        if byte_size < 0:
            raise ValueError("byte_size must be non-negative.")
        if byte_size > self.max_upload_bytes:
            raise UploadLimitExceededError(
                f"Payload size ({byte_size} bytes) exceeds maximum limit of {self._settings.MAX_UPLOAD_MB} MiB."
            )
