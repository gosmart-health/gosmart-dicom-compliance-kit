"""Unit tests for PathSandboxService (REQ-SEC-002, REQ-SEC-007)."""

import hashlib
from pathlib import Path
from typing import Any

import pytest

from gosmart_dck.core.config import Settings
from gosmart_dck.core.exceptions import PathSandboxError, UploadLimitExceededError
from gosmart_dck.service.path_sandbox_service import PathSandboxService


def _make_settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_validate_file_path_allows_file_and_file_uri_inside_sandbox(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "allowed"
    nested_dir = allowed_dir / "series_01"
    nested_dir.mkdir(parents=True)
    dcm_file = nested_dir / "synthetic.dcm"
    dcm_file.write_bytes(b"synthetic-bytes")

    sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(allowed_dir),)))

    resolved_plain = sandbox.validate_file_path(str(dcm_file))
    assert resolved_plain == dcm_file.resolve()

    resolved_uri = sandbox.validate_file_path(dcm_file.resolve().as_uri())
    assert resolved_uri == dcm_file.resolve()

    resolved_dir = sandbox.validate_directory_path(nested_dir)
    assert resolved_dir == nested_dir.resolve()


def test_validate_file_path_rejects_traversal_outside_sandbox(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "allowed"
    outside_dir = tmp_path / "outside"
    allowed_dir.mkdir()
    outside_dir.mkdir()
    secret_file = outside_dir / "outside.dcm"
    secret_file.write_bytes(b"outside")

    sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(allowed_dir),)))

    traversal = f"{allowed_dir}/../outside/outside.dcm"
    with pytest.raises(PathSandboxError, match="outside GOSMART_DCK_ALLOWED_INPUT_DIRS"):
        sandbox.validate_file_path(traversal)


def test_validate_file_path_rejects_escaping_symlink(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "allowed"
    outside_dir = tmp_path / "outside"
    allowed_dir.mkdir()
    outside_dir.mkdir()
    outside_target = outside_dir / "escaped.dcm"
    outside_target.write_bytes(b"escaped")

    escape_link = allowed_dir / "link.dcm"
    escape_link.symlink_to(outside_target)

    sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(allowed_dir),)))

    with pytest.raises(PathSandboxError, match="outside GOSMART_DCK_ALLOWED_INPUT_DIRS"):
        sandbox.validate_file_path(escape_link)


def test_validate_file_path_rejects_disallowed_schemes_and_invalid_inputs(tmp_path: Path) -> None:
    sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),)))

    with pytest.raises(PathSandboxError, match="non-empty"):
        sandbox.validate_file_path("   ")

    with pytest.raises(PathSandboxError, match="s3://"):
        sandbox.validate_file_path("s3://bucket/study.dcm")

    with pytest.raises(PathSandboxError, match="authority"):
        sandbox.validate_file_path("file://remote-server/share/study.dcm")

    with pytest.raises(PathSandboxError, match="does not exist"):
        sandbox.validate_file_path(tmp_path / "missing.dcm")

    with pytest.raises(PathSandboxError, match="not a regular file"):
        sandbox.validate_file_path(tmp_path)

    sample = tmp_path / "sample.dcm"
    sample.write_bytes(b"1234")
    with pytest.raises(PathSandboxError, match="not a directory"):
        sandbox.validate_directory_path(sample)


def test_enforce_upload_size_ceiling(tmp_path: Path) -> None:
    sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),), MAX_UPLOAD_MB=1))
    sandbox.enforce_upload_size(1024 * 1024)

    with pytest.raises(UploadLimitExceededError, match="1 MiB"):
        sandbox.enforce_upload_size(1024 * 1024 + 1)

    with pytest.raises(ValueError, match="non-negative"):
        sandbox.enforce_upload_size(-1)


def test_read_only_file_preservation(tmp_path: Path) -> None:
    dcm_path = tmp_path / "readonly.dcm"
    payload = b"read-only-synthetic-content"
    dcm_path.write_bytes(payload)
    dcm_path.chmod(0o444)
    digest_before = hashlib.sha256(dcm_path.read_bytes()).hexdigest()

    try:
        sandbox = PathSandboxService(settings=_make_settings(ALLOWED_INPUT_DIRS=(str(tmp_path),)))
        resolved = sandbox.validate_file_path(dcm_path)
        assert resolved == dcm_path.resolve()
        assert hashlib.sha256(dcm_path.read_bytes()).hexdigest() == digest_before
    finally:
        dcm_path.chmod(0o644)
