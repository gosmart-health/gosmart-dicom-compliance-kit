"""Unit tests for gosmart_dck.core.logging (structlog, 7-day rotation, zero-PHI scrubbing)."""

import json
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from gosmart_dck.core.config import Settings
from gosmart_dck.core.logging import (
    bind_log_context,
    clear_log_context,
    get_logger,
    setup_logging,
    unbind_log_context,
)
from gosmart_dck.core.phi import REDACTED_PLACEHOLDER


def _cleanup_root_handlers() -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, TimedRotatingFileHandler):
            handler.close()
        root.removeHandler(handler)


def test_get_logger_does_not_mutate_root_handlers() -> None:
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    logger = get_logger("gosmart_dck.sdk.test")
    assert logger is not None
    assert list(root.handlers) == original_handlers


def test_logging_setup_7_day_rotation_and_framework_propagation(tmp_path: Path) -> None:
    try:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            LOG_DIR=str(tmp_path),
            LOG_FILE="test_rotation.log",
            LOG_ROTATION_DAYS=7,
            LOG_BACKUP_COUNT=8,
            LOG_TO_FILE=True,
            LOG_FORMAT="json",
        )
        setup_logging(settings)

        root = logging.getLogger()
        file_handlers = [h for h in root.handlers if isinstance(h, TimedRotatingFileHandler)]
        assert len(file_handlers) == 1
        fh = file_handlers[0]
        assert fh.when == "D"
        assert fh.interval in (7, 7 * 86400)
        assert fh.backupCount == 8

        for framework_logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "httpx", "pydicom"):
            fw_logger = logging.getLogger(framework_logger_name)
            assert fw_logger.handlers == []
            assert fw_logger.propagate is True
    finally:
        _cleanup_root_handlers()


def test_structlog_json_context_and_zero_phi_scrubbing(tmp_path: Path) -> None:
    try:
        log_path = tmp_path / "test_json.log"
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            LOG_DIR=str(tmp_path),
            LOG_FILE="test_json.log",
            LOG_TO_FILE=True,
            LOG_FORMAT="json",
        )
        setup_logging(settings)

        logger = get_logger("test.gosmart_dck")
        bind_log_context(
            request_id="REQ-1001",
            run_id="RUN-2002",
            sop_class_uid="1.2.840.10008.5.1.4.1.1.2",
            temp_key="ephemeral",
        )
        unbind_log_context("temp_key")

        logger.info(
            "validation_completed",
            modality="CT",
            frame_count=128,
            duration_ms=42.5,
            patient_name="DOE^JANE",
            nested={"patient_id": "MRN-99999", "safe_metric": 0.99},
        )
        clear_log_context()

        for handler in logging.getLogger().handlers:
            handler.flush()

        assert log_path.exists()
        lines = [line.strip() for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(lines) >= 1

        record = json.loads(lines[-1])
        assert record["event"] == "validation_completed"
        assert record["request_id"] == "REQ-1001"
        assert record["run_id"] == "RUN-2002"
        assert record["sop_class_uid"] == "1.2.840.10008.5.1.4.1.1.2"
        assert "temp_key" not in record
        assert record["modality"] == "CT"
        assert record["frame_count"] == 128
        assert record["duration_ms"] == 42.5
        # Defensive zero-PHI scrubbing (REQ-SEC-004)
        assert record["patient_name"] == REDACTED_PLACEHOLDER
        assert record["nested"]["patient_id"] == REDACTED_PLACEHOLDER
        assert record["nested"]["safe_metric"] == 0.99
        assert "timestamp" in record
        assert record["level"] == "info"
    finally:
        clear_log_context()
        _cleanup_root_handlers()


def test_logging_setup_console_mode_without_file(tmp_path: Path) -> None:
    try:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            LOG_DIR=str(tmp_path),
            LOG_TO_FILE=False,
            LOG_FORMAT="console",
        )
        setup_logging(settings)

        root = logging.getLogger()
        assert len(root.handlers) == 1
        assert not any(isinstance(h, TimedRotatingFileHandler) for h in root.handlers)
    finally:
        _cleanup_root_handlers()
