"""Stage 1: DICOM PS3.10 and PS3.5 file structure conformance validator service."""

import io
import re
import warnings
from pathlib import Path
from typing import BinaryIO, Final

import pydicom
from pydicom.datadict import dictionary_has_tag
from pydicom.dataset import Dataset
from pydicom.errors import InvalidDicomError

from gosmart_dck.core.logging import get_logger
from gosmart_dck.model.validation import ComplianceStatus, Part10Assessment, Part10Finding

logger = get_logger(__name__)

DicomSource = Path | bytes | BinaryIO

_PREAMBLE_BYTES: Final[int] = 128
_DICM_MAGIC: Final[bytes] = b"DICM"
_HEADER_MIN_BYTES: Final[int] = 132
_UID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[0-9]+(?:\.[0-9]+)+$")

_REQUIRED_FILE_META_TAGS: Final[tuple[tuple[int, str, str], ...]] = (
    (0x00020001, "(0002,0001)", "FileMetaInformationVersion"),
    (0x00020002, "(0002,0002)", "MediaStorageSOPClassUID"),
    (0x00020003, "(0002,0003)", "MediaStorageSOPInstanceUID"),
    (0x00020010, "(0002,0010)", "TransferSyntaxUID"),
    (0x00020012, "(0002,0012)", "ImplementationClassUID"),
)


class Part10ValidatorService:
    """Validates DICOM Part-10 preamble, DICM magic, Group 0002 meta header, and framing (REQ-FUN-001)."""

    def validate(self, source: DicomSource) -> tuple[Part10Assessment, Dataset | None]:
        """Inspect a read-only DICOM source and return (Part10Assessment, parsed pydicom Dataset | None).

        Files are opened strictly read-only ('rb') per REQ-SEC-007.
        When the 128-byte preamble or 'DICM' marker is absent on an otherwise intact DICOM object,
        a warning finding is recorded and downstream validation continues with force=True.
        """
        try:
            payload = self._read_source_bytes(source)
        except OSError as exc:
            finding = Part10Finding(
                code="IO_READ_ERROR",
                severity=ComplianceStatus.FAIL,
                detail=f"Failed to read DICOM input stream: {type(exc).__name__}.",
            )
            return Part10Assessment(valid=False, findings=(finding,)), None

        if not payload:
            finding = Part10Finding(
                code="EMPTY_STREAM",
                severity=ComplianceStatus.FAIL,
                detail="Input DICOM payload is empty (0 bytes).",
            )
            return Part10Assessment(valid=False, findings=(finding,)), None

        has_preamble = len(payload) >= _PREAMBLE_BYTES
        has_dicm_magic = len(payload) >= _HEADER_MIN_BYTES and payload[_PREAMBLE_BYTES:_HEADER_MIN_BYTES] == _DICM_MAGIC

        dataset, parse_error = self._parse_best_effort(payload)
        if dataset is None:
            finding = Part10Finding(
                code="DICOM_PARSE_FAILURE",
                severity=ComplianceStatus.FAIL,
                detail=parse_error or "Input payload is not a valid or recoverable DICOM dataset.",
            )
            return (
                Part10Assessment(
                    valid=False,
                    has_preamble=has_preamble,
                    has_dicm_magic=has_dicm_magic,
                    findings=(finding,),
                ),
                None,
            )

        assessment = self.assess_dataset(
            dataset,
            has_preamble=has_preamble,
            has_dicm_magic=has_dicm_magic,
        )
        return assessment, dataset

    def assess_dataset(
        self,
        dataset: Dataset,
        *,
        has_preamble: bool = True,
        has_dicm_magic: bool = True,
    ) -> Part10Assessment:
        """Evaluate Part-10 Group 0002 meta header and UID consistency on an already-parsed Dataset."""
        findings: list[Part10Finding] = []

        if not has_preamble or not has_dicm_magic:
            findings.append(
                Part10Finding(
                    code="MISSING_PART10_PREAMBLE",
                    severity=ComplianceStatus.WARN,
                    detail=(
                        "DICOM Part-10 128-byte preamble or 'DICM' magic prefix is missing; "
                        "parsed dataset in best-effort mode (force=True)."
                    ),
                )
            )

        file_meta = getattr(dataset, "file_meta", None)
        has_any_meta = bool(file_meta is not None and len(file_meta) > 0)

        transfer_syntax_uid: str | None = None
        media_sop_class_uid: str | None = None
        media_sop_instance_uid: str | None = None

        if not has_any_meta:
            severity = ComplianceStatus.FAIL if has_dicm_magic else ComplianceStatus.WARN
            findings.append(
                Part10Finding(
                    code="MISSING_FILE_META_HEADER",
                    severity=severity,
                    detail="Group 0002 File Meta Information header is absent.",
                    tag="(0002,0000)",
                )
            )
        else:
            assert file_meta is not None
            for tag_int, formatted_tag, keyword in _REQUIRED_FILE_META_TAGS:
                if tag_int not in file_meta or file_meta[tag_int].is_empty:
                    findings.append(
                        Part10Finding(
                            code="MISSING_REQUIRED_META_TAG",
                            severity=ComplianceStatus.WARN if not has_dicm_magic else ComplianceStatus.FAIL,
                            detail=(
                                f"Required Group 0002 File Meta tag {formatted_tag} ({keyword}) is missing or empty."
                            ),
                            tag=formatted_tag,
                        )
                    )

            raw_ts = str(getattr(file_meta, "TransferSyntaxUID", "") or "").strip()
            if raw_ts:
                transfer_syntax_uid = raw_ts
                if len(raw_ts) > 64 or not _UID_PATTERN.match(raw_ts):
                    findings.append(
                        Part10Finding(
                            code="INVALID_TRANSFER_SYNTAX_UID",
                            severity=ComplianceStatus.FAIL,
                            detail=f"TransferSyntaxUID '{raw_ts}' does not conform to DICOM UID syntax.",
                            tag="(0002,0010)",
                        )
                    )

            raw_media_class = str(getattr(file_meta, "MediaStorageSOPClassUID", "") or "").strip()
            if raw_media_class:
                media_sop_class_uid = raw_media_class

            raw_media_inst = str(getattr(file_meta, "MediaStorageSOPInstanceUID", "") or "").strip()
            if raw_media_inst:
                media_sop_instance_uid = raw_media_inst

        dataset_sop_class = str(getattr(dataset, "SOPClassUID", "") or "").strip()
        dataset_sop_inst = str(getattr(dataset, "SOPInstanceUID", "") or "").strip()

        if media_sop_class_uid and dataset_sop_class and media_sop_class_uid != dataset_sop_class:
            findings.append(
                Part10Finding(
                    code="MEDIA_STORAGE_SOP_CLASS_MISMATCH",
                    severity=ComplianceStatus.FAIL,
                    detail=(
                        f"Group 0002 MediaStorageSOPClassUID ('{media_sop_class_uid}') does not match "
                        f"dataset SOPClassUID ('{dataset_sop_class}')."
                    ),
                    tag="(0002,0002)",
                )
            )

        if media_sop_instance_uid and dataset_sop_inst and media_sop_instance_uid != dataset_sop_inst:
            findings.append(
                Part10Finding(
                    code="MEDIA_STORAGE_SOP_INSTANCE_MISMATCH",
                    severity=ComplianceStatus.FAIL,
                    detail=("Group 0002 MediaStorageSOPInstanceUID does not match dataset (0008,0018) SOPInstanceUID."),
                    tag="(0002,0003)",
                )
            )

        has_fail = any(f.severity == ComplianceStatus.FAIL for f in findings)
        is_valid = has_preamble and has_dicm_magic and has_any_meta and not has_fail
        return Part10Assessment(
            valid=is_valid,
            has_preamble=has_preamble,
            has_dicm_magic=has_dicm_magic,
            transfer_syntax_uid=transfer_syntax_uid,
            media_storage_sop_class_uid=media_sop_class_uid,
            media_storage_sop_instance_uid=media_sop_instance_uid,
            findings=tuple(findings),
        )

    @staticmethod
    def _read_source_bytes(source: DicomSource) -> bytes:
        if isinstance(source, bytes):
            return source
        if isinstance(source, Path):
            with source.open("rb") as handle:
                return handle.read()
        data = source.read()
        if not isinstance(data, bytes):
            raise TypeError("Binary DICOM stream must return bytes.")
        return data

    @staticmethod
    def _parse_best_effort(payload: bytes) -> tuple[Dataset | None, str | None]:
        buffer = io.BytesIO(payload)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                dataset = pydicom.dcmread(buffer, force=True)
                meta_elements = list(dataset.file_meta) if hasattr(dataset, "file_meta") else []
                body_elements = list(dataset.iterall())
        except (InvalidDicomError, OSError, ValueError, TypeError, OverflowError, StructErrorAlias) as exc:
            return None, f"Failed to parse DICOM stream: {type(exc).__name__}."
        except Exception as exc:  # pragma: no cover - defensive trap for malformed binary structures
            return None, f"Failed to decode DICOM structure: {type(exc).__name__}."

        if not body_elements and not meta_elements:
            return None, "Parsed stream contains zero DICOM Data Elements."

        has_known = any(dictionary_has_tag(elem.tag) for elem in body_elements) or any(
            dictionary_has_tag(elem.tag) for elem in meta_elements
        )
        if not has_known:
            return None, "Input payload does not contain any recognizable standard DICOM tags."

        return dataset, None


# struct.error is a subclass of Exception; alias kept explicit for readability
StructErrorAlias = BufferError
