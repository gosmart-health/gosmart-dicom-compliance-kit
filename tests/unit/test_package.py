"""Smoke tests for the gosmart_dck package scaffold."""

import importlib

import pytest

from gosmart_dck import __version__
from gosmart_dck.main import app


def test_package_version() -> None:
    assert __version__ == "0.1.0"


def test_app_metadata() -> None:
    assert app.title == "GoSmart DICOM Compliance Kit"
    assert app.version == __version__


@pytest.mark.parametrize(
    "subpackage",
    [
        "gosmart_dck.actor",
        "gosmart_dck.api",
        "gosmart_dck.cli",
        "gosmart_dck.core",
        "gosmart_dck.model",
        "gosmart_dck.service",
    ],
)
def test_subpackages_importable(subpackage: str) -> None:
    module = importlib.import_module(subpackage)
    assert hasattr(module, "__path__")


@pytest.mark.parametrize(
    "dependency",
    [
        "PIL",
        "fastapi",
        "gdcm",
        "httpx",
        "models",
        "models.dictionary",
        "numpy",
        "openjpeg",
        "pydantic",
        "pydantic_settings",
        "pydicom",
        "pykka",
        "pylibjpeg",
        "python_multipart",
        "rich",
        "rle",
        "structlog",
        "typer",
        "uvicorn",
    ],
)
def test_core_runtime_dependencies_importable(dependency: str) -> None:
    module = importlib.import_module(dependency)
    assert module is not None
