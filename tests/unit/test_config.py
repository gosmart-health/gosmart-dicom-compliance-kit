"""Unit tests for gosmart_dck.core.config (Settings and .env resolution)."""

import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from gosmart_dck import __version__
from gosmart_dck.core.config import (
    _ROOT_ENV_FILE,
    _TESTS_ENV_FILE,
    PatientNamePolicy,
    Settings,
    _resolve_env_files,
    get_settings,
)


def _settings_with_env_file(_env_file: Any, **kwargs: Any) -> Settings:
    """Instantiate Settings with a specific _env_file override for deterministic tests."""
    return Settings(_env_file=_env_file, **kwargs)


def test_default_settings_security_and_logging() -> None:
    with patch.dict(os.environ, {}, clear=True):
        settings = _settings_with_env_file(_env_file=None)
        assert settings.APP_NAME == "GoSmart DICOM Compliance Kit"
        assert settings.APP_VERSION == __version__
        assert settings.HOST == "127.0.0.1"
        assert settings.PORT == 8082
        assert settings.API_V1_PREFIX == "/api/v1"
        assert settings.ALLOWED_INPUT_DIRS == (".",)
        assert settings.MAX_UPLOAD_MB == 512
        assert settings.MAX_FILES_PER_REQUEST == 64
        assert settings.ALLOW_REMOTE_URIS is True
        assert settings.ALLOWED_REMOTE_HOSTS == ()
        assert settings.URI_FETCH_TIMEOUT_SEC == 30.0
        assert settings.STORAGE_TTL_SEC == 3600
        assert settings.STORAGE_MAX_ITEMS == 512
        assert settings.STORAGE_MAX_MEMORY_MB == 1024
        assert settings.RELEASE_DATASET_AFTER_ANALYSIS is False
        assert settings.REPORT_DIR == "./reports"
        assert settings.REPORT_TTL_SEC == 86400
        assert settings.REDACT_PHI is True
        assert settings.PATIENT_NAME_POLICY == PatientNamePolicy.STANDARD
        assert settings.DICTIONARY_BASE_URL == "https://ds.gosmart.health"
        assert settings.DICTIONARY_API_KEY is None
        assert settings.DICTIONARY_TIMEOUT_SEC == 10.0
        assert settings.DICTIONARY_MAX_RETRIES == 2
        assert settings.DICTIONARY_CACHE_MAX_SIZE == 2048
        assert settings.DICTIONARY_CACHE_TTL_SEC == 3600
        assert settings.LOG_LEVEL == "INFO"
        assert settings.LOG_FORMAT == "json"
        assert settings.LOG_TO_FILE is True
        assert settings.LOG_DIR == "./logs"
        assert settings.LOG_FILE == "gosmart_dck.log"
        assert settings.LOG_ROTATION_DAYS == 7
        assert settings.LOG_BACKUP_COUNT == 8


def test_settings_env_overrides_and_secret_masking(tmp_path: Path) -> None:
    allowed_dir_a = str(tmp_path / "studies_a")
    allowed_dir_b = str(tmp_path / "studies_b")
    custom_env = {
        "GOSMART_DCK_HOST": "127.0.0.1",
        "GOSMART_DCK_PORT": "9090",
        "GOSMART_DCK_ALLOWED_INPUT_DIRS": f"{allowed_dir_a}, {allowed_dir_b}",
        "GOSMART_DCK_MAX_UPLOAD_MB": "256",
        "GOSMART_DCK_MAX_FILES_PER_REQUEST": "32",
        "GOSMART_DCK_ALLOW_REMOTE_URIS": "false",
        "GOSMART_DCK_ALLOWED_REMOTE_HOSTS": "PACS.INTERNAL, fixtures.LOCAL",
        "GOSMART_DCK_URI_FETCH_TIMEOUT_SEC": "12.5",
        "GOSMART_DCK_STORAGE_TTL_SEC": "1800",
        "GOSMART_DCK_STORAGE_MAX_ITEMS": "128",
        "GOSMART_DCK_STORAGE_MAX_MEMORY_MB": "512",
        "GOSMART_DCK_RELEASE_DATASET_AFTER_ANALYSIS": "true",
        "GOSMART_DCK_REDACT_PHI": "false",
        "GOSMART_DCK_PATIENT_NAME_POLICY": " STRICT ",
        "GOSMART_DCK_DICTIONARY_BASE_URL": "https://dict.internal.local:8443",
        "GOSMART_DCK_DICTIONARY_API_KEY": "gs_dict_super_secret_token",
        "GOSMART_DCK_DICTIONARY_TIMEOUT_SEC": "15.5",
        "GOSMART_DCK_LOG_LEVEL": "DEBUG",
        "GOSMART_DCK_LOG_FORMAT": "console",
        "GOSMART_DCK_LOG_ROTATION_DAYS": "14",
        "GOSMART_DCK_LOG_BACKUP_COUNT": "4",
    }
    with patch.dict(os.environ, custom_env, clear=True):
        settings = _settings_with_env_file(_env_file=None)
        assert settings.PORT == 9090
        assert settings.ALLOWED_INPUT_DIRS == (allowed_dir_a, allowed_dir_b)
        assert settings.resolved_allowed_input_dirs() == (
            Path(allowed_dir_a).resolve(),
            Path(allowed_dir_b).resolve(),
        )
        assert settings.MAX_UPLOAD_MB == 256
        assert settings.MAX_FILES_PER_REQUEST == 32
        assert settings.ALLOW_REMOTE_URIS is False
        assert settings.ALLOWED_REMOTE_HOSTS == ("pacs.internal", "fixtures.local")
        assert settings.URI_FETCH_TIMEOUT_SEC == 12.5
        assert settings.STORAGE_TTL_SEC == 1800
        assert settings.STORAGE_MAX_ITEMS == 128
        assert settings.STORAGE_MAX_MEMORY_MB == 512
        assert settings.RELEASE_DATASET_AFTER_ANALYSIS is True
        assert settings.REDACT_PHI is False
        assert settings.PATIENT_NAME_POLICY == PatientNamePolicy.STRICT
        assert settings.DICTIONARY_BASE_URL == "https://dict.internal.local:8443"
        assert settings.DICTIONARY_API_KEY is not None
        assert settings.DICTIONARY_API_KEY.get_secret_value() == "gs_dict_super_secret_token"
        assert "gs_dict_super_secret_token" not in repr(settings)
        assert settings.DICTIONARY_TIMEOUT_SEC == 15.5
        assert settings.LOG_LEVEL == "DEBUG"
        assert settings.LOG_FORMAT == "console"
        assert settings.LOG_ROTATION_DAYS == 14
        assert settings.LOG_BACKUP_COUNT == 4


def test_patient_name_policy_rejects_invalid_value() -> None:
    with patch.dict(os.environ, {"GOSMART_DCK_PATIENT_NAME_POLICY": "lenient"}, clear=True):
        with pytest.raises(ValidationError):
            _settings_with_env_file(_env_file=None)


def test_allowed_input_dirs_json_array_parsing() -> None:
    custom_env = {
        "GOSMART_DCK_ALLOWED_INPUT_DIRS": '["/tmp/a", "/tmp/b"]',
        "GOSMART_DCK_ALLOWED_REMOTE_HOSTS": '["HostA.local", "HostB.local"]',
    }
    with patch.dict(os.environ, custom_env, clear=True):
        settings = _settings_with_env_file(_env_file=None)
        assert settings.ALLOWED_INPUT_DIRS == ("/tmp/a", "/tmp/b")
        assert settings.ALLOWED_REMOTE_HOSTS == ("hosta.local", "hostb.local")


def test_settings_immutability() -> None:
    with patch.dict(os.environ, {}, clear=True):
        settings = _settings_with_env_file(_env_file=None)
        with pytest.raises(ValidationError):
            settings.PORT = 9999  # type: ignore[misc]


def test_resolve_env_files_pytest_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    env_files = _resolve_env_files()
    assert env_files[0] == _ROOT_ENV_FILE
    assert env_files[1] == _TESTS_ENV_FILE


def test_resolve_env_files_excludes_tests_env_outside_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(_ROOT_ENV_FILE.parent)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    env_files = _resolve_env_files()
    assert env_files == (_ROOT_ENV_FILE,)


def test_tests_env_overrides_root_env(tmp_path: Path) -> None:
    root_env = tmp_path / ".env"
    tests_env = tmp_path / "tests.env"
    root_env.write_text("GOSMART_DCK_APP_NAME=RootDCK\nGOSMART_DCK_PORT=8082\n", encoding="utf-8")
    tests_env.write_text("GOSMART_DCK_PORT=8899\n", encoding="utf-8")

    with patch.dict(os.environ, {}, clear=True):
        settings = _settings_with_env_file(_env_file=(root_env, tests_env))
        assert settings.APP_NAME == "RootDCK"
        assert settings.PORT == 8899


def test_get_settings_returns_cached_instance() -> None:
    get_settings.cache_clear()
    first = get_settings()
    second = get_settings()
    assert first is second
    get_settings.cache_clear()
