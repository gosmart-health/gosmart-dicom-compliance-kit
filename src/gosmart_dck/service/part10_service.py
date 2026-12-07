"""Stage 1: DICOM PS3.10 and PS3.5 file structure conformance validator service."""

from pathlib import Path
from typing import BinaryIO

from pydicom.dataset import Dataset

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.validation import Part10Assessment

logger = get_logger(__name__)

DicomSource = Path | bytes | BinaryIO


class Part10ValidatorService:
    """Validates DICOM Part-10 preamble, DICM magic, Group 0002 meta header, and framing (REQ-FUN-001)."""

    def validate(self, source: DicomSource) -> tuple[Part10Assessment, Dataset | None]:
        """Inspect a read-only DICOM source and return (Part10Assessment, parsed pydicom Dataset | None).

        Files must be opened strictly read-only ('rb') per REQ-SEC-007.
        """
        raise NotImplementedError("Part10ValidatorService.validate is not yet implemented.")
