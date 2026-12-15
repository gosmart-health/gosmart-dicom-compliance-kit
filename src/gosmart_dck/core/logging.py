"""Industrial-strength structured logging with structlog and 7-day auto-rotation."""

import logging
import sys
from collections.abc import MutableMapping
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any, Final

import structlog
from structlog.contextvars import bind_contextvars, clear_contextvars, merge_contextvars, unbind_contextvars
from structlog.stdlib import BoundLogger, LoggerFactory, ProcessorFormatter
from structlog.typing import EventDict, WrappedLogger

from gosmart_dck.core.config import Settings, get_settings
from gosmart_dck.core.phi import REDACTED_PLACEHOLDER

# Defensive zero-PHI key scrubbing set (REQ-SEC-004).
# Operational log records must never carry raw patient or attribute values.
_FORBIDDEN_PHI_LOG_KEYS: Final[frozenset[str]] = frozenset(
    {
        "patient_name",
        "patient_id",
        "patient_birth_date",
        "patient_address",
        "accession_number",
        "referring_physician",
        "raw_value",
        "display_value",
        "dicom_payload",
    }
)


def _scrub_phi_mapping(mapping: MutableMapping[str, Any]) -> None:
    """Recursively mask forbidden PHI keys inside structured log event payloads."""
    for key, value in list(mapping.items()):
        if str(key).lower() in _FORBIDDEN_PHI_LOG_KEYS:
            mapping[key] = REDACTED_PLACEHOLDER
        elif isinstance(value, MutableMapping):
            _scrub_phi_mapping(value)


def _scrub_phi_log_fields(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Structlog processor enforcing zero-PHI hygiene on log event fields."""
    _scrub_phi_mapping(event_dict)
    return event_dict


def setup_logging(settings: Settings | None = None) -> None:
    """Configure structured logging with structlog and 7-day rotating JSON Lines file output.

    Note: Library modules must obtain loggers via ``get_logger(__name__)`` without calling
    ``setup_logging()`` at import time so host processes (such as GoSmart Graphite) retain
    full ownership of root logging handlers.
    """
    cfg = settings or get_settings()
    log_level = getattr(logging, cfg.LOG_LEVEL.upper(), logging.INFO)

    # 1. Pre-chain for standard library log records arriving at the handler
    foreign_pre_chain: list[Any] = [
        merge_contextvars,
        _scrub_phi_log_fields,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]

    # 2. Configure structlog pipeline
    structlog.configure(
        processors=[
            merge_contextvars,
            structlog.stdlib.filter_by_level,
            _scrub_phi_log_fields,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=LoggerFactory(),
        wrapper_class=BoundLogger,
        cache_logger_on_first_use=True,
    )

    # 3. Create Console Handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(log_level)

    if cfg.LOG_FORMAT.lower() == "console":
        console_formatter = ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processors=[
                ProcessorFormatter.remove_processors_meta,
                structlog.dev.ConsoleRenderer(colors=True),
            ],
        )
    else:
        # Default to JSON for structured output
        console_formatter = ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processors=[
                ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
    console_handler.setFormatter(console_formatter)

    handlers: list[logging.Handler] = [console_handler]

    # 4. Create 7-Day Timed Rotating File Handler (JSON Lines)
    if cfg.LOG_TO_FILE:
        log_dir = Path(cfg.LOG_DIR).resolve()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file_path = log_dir / cfg.LOG_FILE

        file_handler = TimedRotatingFileHandler(
            filename=str(log_file_path),
            when="D",
            interval=cfg.LOG_ROTATION_DAYS,  # Auto-rotate every 7 days by default
            backupCount=cfg.LOG_BACKUP_COUNT,  # Keep 8 rotation backups by default
            encoding="utf-8",
        )
        file_handler.setLevel(log_level)

        file_formatter = ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processors=[
                ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
        file_handler.setFormatter(file_formatter)
        handlers.append(file_handler)

    # 5. Attach handlers to the standard library root logger
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(log_level)
    for handler in handlers:
        root_logger.addHandler(handler)

    # 6. Re-route framework and DICOM library loggers through the unified handlers
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "httpx", "pydicom"):
        sub_logger = logging.getLogger(logger_name)
        sub_logger.handlers.clear()
        sub_logger.propagate = True


def get_logger(name: str | None = None) -> BoundLogger:
    """Return a configured structlog BoundLogger instance without mutating root handlers."""
    return structlog.get_logger(name)


def bind_log_context(**kwargs: Any) -> None:
    """Bind contextual key-value pairs (JSON serializable, non-PHI) for subsequent logs in this context."""
    bind_contextvars(**kwargs)


def unbind_log_context(*keys: str) -> None:
    """Unbind specific contextual keys from the active logging context."""
    unbind_contextvars(*keys)


def clear_log_context() -> None:
    """Clear all contextual log values from the active logging context."""
    clear_contextvars()
