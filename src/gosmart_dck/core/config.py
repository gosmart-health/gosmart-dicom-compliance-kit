"""Standardized Pydantic v2 configuration for GoSmart DICOM Compliance Kit."""

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from gosmart_dck import __version__

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_ROOT_ENV_FILE = PROJECT_ROOT / ".env"
_TESTS_ENV_FILE = PROJECT_ROOT / "tests" / ".env"


def _resolve_env_files() -> tuple[Path, ...]:
    """Resolve .env files: project-root .env first, then tests/.env during pytest runs."""
    env_files: list[Path] = [_ROOT_ENV_FILE]
    if "pytest" in sys.modules:
        env_files.append(_TESTS_ENV_FILE)
    cwd_env = Path(".env").resolve()
    if cwd_env not in (_ROOT_ENV_FILE, _TESTS_ENV_FILE):
        env_files.append(cwd_env)
    return tuple(env_files)


class Settings(BaseSettings):
    """Application settings loaded from environment variables (GOSMART_DCK_*) and .env files."""

    model_config = SettingsConfigDict(
        env_prefix="GOSMART_DCK_",
        env_file=_resolve_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # Server Core Settings
    APP_NAME: str = Field(
        default="GoSmart DICOM Compliance Kit",
        description="Application display name",
    )
    APP_VERSION: str = Field(
        default=__version__,
        description="Application and OpenAPI version",
    )
    DEBUG: bool = Field(
        default=False,
        description="Enable debug mode",
    )
    HOST: str = Field(
        default="127.0.0.1",
        description="FastAPI bind host (loopback-only default; front with LiteSpeed/Nginx if proxied internally)",
    )
    PORT: int = Field(
        default=8082,
        ge=1,
        le=65535,
        description="FastAPI HTTP listen port",
    )
    RELOAD: bool = Field(
        default=False,
        description="Uvicorn auto-reload flag for local development",
    )
    API_V1_PREFIX: str = Field(
        default="/api/v1",
        description="REST API v1 router prefix",
    )

    # Local Storage, Filesystem Sandbox & PHI Protection
    ALLOWED_INPUT_DIRS: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(".",),
        description="Allowlisted local directory roots permitted for file_path / directory_path API requests",
    )
    MAX_UPLOAD_MB: int = Field(
        default=512,
        gt=0,
        description="Maximum permitted multipart DICOM file upload size in MiB",
    )
    REPORT_DIR: str = Field(
        default="./reports",
        description="Local directory where per-run CSV compliance reports are written",
    )
    REPORT_TTL_SEC: int = Field(
        default=86400,
        gt=0,
        description="Retention TTL in seconds (default 24h) before generated CSV report folders are auto-purged",
    )
    REDACT_PHI: bool = Field(
        default=True,
        description="Mask PS3.15 / PHI attribute values as [REDACTED] in element_compliance.csv",
    )

    # GoSmart Dictionary Service REST Client & Cache Settings
    DICTIONARY_BASE_URL: str = Field(
        default="http://127.0.0.1:8081",
        description="Base URL of the GoSmart Dictionary Service REST API",
    )
    DICTIONARY_API_KEY: SecretStr | None = Field(
        default=None,
        description="Optional outbound SecretStr API key (gs_dict_*) or Bearer token for GoSmart Dictionary Service",
    )
    DICTIONARY_TIMEOUT_SEC: float = Field(
        default=10.0,
        gt=0.0,
        description="HTTP request timeout in seconds for Dictionary Service calls",
    )
    DICTIONARY_MAX_RETRIES: int = Field(
        default=2,
        ge=0,
        description="Maximum number of bounded exponential-backoff retries on transient Dictionary Service failures",
    )
    DICTIONARY_CACHE_MAX_SIZE: int = Field(
        default=2048,
        gt=0,
        description="Maximum number of entries in the in-memory LRU Dictionary specification cache",
    )
    DICTIONARY_CACHE_TTL_SEC: int = Field(
        default=3600,
        gt=0,
        description="TTL in seconds for cached Dictionary specifications",
    )

    # Logging Configuration (structlog & 7-day rotation)
    LOG_LEVEL: str = Field(
        default="INFO",
        description="Application log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    LOG_FORMAT: str = Field(
        default="json",
        description="Console stream output format ('json' or 'console')",
    )
    LOG_TO_FILE: bool = Field(
        default=True,
        description="Enable auto-rotating JSON Lines file logging",
    )
    LOG_DIR: str = Field(
        default="./logs",
        description="Local directory for rotating application log files",
    )
    LOG_FILE: str = Field(
        default="gosmart_dck.log",
        description="Base filename for the active structured log file",
    )
    LOG_ROTATION_DAYS: int = Field(
        default=7,
        gt=0,
        description="Auto-rotate log files every N days (1-week default)",
    )
    LOG_BACKUP_COUNT: int = Field(
        default=8,
        ge=0,
        description="Number of rotated 7-day log archive files to retain",
    )

    @field_validator("ALLOWED_INPUT_DIRS", mode="before")
    @classmethod
    def _parse_allowed_input_dirs(cls, value: Any) -> tuple[str, ...]:
        """Parse ALLOWED_INPUT_DIRS from JSON array, comma-separated string, or sequence."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return ()
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("ALLOWED_INPUT_DIRS JSON value must be a list of directory paths.")
                return tuple(str(item).strip() for item in parsed if str(item).strip())
            return tuple(part.strip() for part in stripped.split(",") if part.strip())
        if isinstance(value, (list, tuple, set, frozenset)):
            return tuple(str(item).strip() for item in value if str(item).strip())
        raise ValueError("ALLOWED_INPUT_DIRS must be a sequence or string of directory paths.")

    def resolved_allowed_input_dirs(self) -> tuple[Path, ...]:
        """Return canonical resolved Path objects for all allowlisted input roots."""
        return tuple(Path(raw_dir).expanduser().resolve() for raw_dir in self.ALLOWED_INPUT_DIRS)


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
