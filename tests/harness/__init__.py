"""Controlled DICOM failure corpus generator and verification harness."""

from tests.harness.mr_failure_generator import (
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SAMPLE_MR_DIR,
    FailureFixtureSpec,
    GenerationManifest,
    generate_mr_failure_corpus,
)

__all__ = [
    "DEFAULT_OUTPUT_DIR",
    "DEFAULT_SAMPLE_MR_DIR",
    "FailureFixtureSpec",
    "GenerationManifest",
    "generate_mr_failure_corpus",
]
