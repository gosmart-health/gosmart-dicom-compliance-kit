"""Smoke tests for the gosmart_dck package scaffold."""

from gosmart_dck import __version__
from gosmart_dck.main import app


def test_package_version() -> None:
    assert __version__ == "0.1.0"


def test_app_metadata() -> None:
    assert app.title == "GoSmart DICOM Compliance Kit"
    assert app.version == __version__
