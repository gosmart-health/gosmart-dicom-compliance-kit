"""DICOM PS3.15 Basic Confidentiality Profile PHI redaction utilities."""

from dataclasses import dataclass
from typing import Final

REDACTED_PLACEHOLDER: Final[str] = "[REDACTED]"

# Person Name VR is always treated as potentially identifying under PS3.15 Basic Profile.
PS315_FALLBACK_VRS: Final[frozenset[str]] = frozenset({"PN"})

# Built-in fallback set of canonical 8-hex-digit DICOM tags covered by PS3.15 Basic Profile
# (used alongside dynamic DicomConfidentialityProfile flags from GoSmart Dictionary Service).
PS315_FALLBACK_TAGS: Final[frozenset[str]] = frozenset(
    {
        # Study / Accession / Institution / Physician identifiers
        "00080050",  # AccessionNumber
        "00080080",  # InstitutionName
        "00080081",  # InstitutionAddress
        "00080090",  # ReferringPhysicianName
        "00080092",  # ReferringPhysicianAddress
        "00080094",  # ReferringPhysicianTelephoneNumbers
        "00081010",  # StationName
        "00081040",  # InstitutionalDepartmentName
        "00081048",  # PhysiciansOfRecord
        "00081050",  # PerformingPhysicianName
        "00081060",  # NameOfPhysiciansReadingStudy
        "00081070",  # OperatorsName
        # Patient demographics & identifiers
        "00100010",  # PatientName
        "00100020",  # PatientID
        "00100021",  # IssuerOfPatientID
        "00100030",  # PatientBirthDate
        "00100032",  # PatientBirthTime
        "00100040",  # PatientSex
        "00101000",  # OtherPatientIDs
        "00101001",  # OtherPatientNames
        "00101005",  # PatientBirthName
        "00101010",  # PatientAge
        "00101040",  # PatientAddress
        "00101060",  # PatientMotherBirthName
        "00102154",  # PatientTelephoneNumbers
        "00102160",  # EthnicGroup
        "00102180",  # Occupation
        "001021B0",  # AdditionalPatientHistory
        "00104000",  # PatientComments
        # Clinical / Administrative identifiers
        "00181000",  # DeviceSerialNumber
        "00200010",  # StudyID
        "00380010",  # AdmissionID
        "00380300",  # CurrentPatientLocation
        "00380400",  # PatientInstitutionResidence
        "00400275",  # RequestAttributesSequence
    }
)


def normalize_dicom_tag(tag: str) -> str:
    """Normalize a DICOM tag representation such as '(0010,0010)' or '0010,0010' to '00100010'."""
    cleaned = tag.strip().upper().replace("(", "").replace(")", "").replace(",", "").replace(" ", "")
    if cleaned.startswith("0X"):
        cleaned = cleaned[2:]
    return cleaned


@dataclass(frozen=True, slots=True)
class PhiRedactor:
    """Deterministic serializer-time redactor for DICOM PS3.15 Basic Profile attributes."""

    enabled: bool = True
    extra_tags: frozenset[str] = frozenset()

    def should_redact(
        self,
        *,
        tag: str,
        vr: str | None = None,
        ps315_confidentiality_basic: bool = False,
    ) -> bool:
        """Return True when the element's serialized display value must be redacted."""
        if not self.enabled:
            return False
        if ps315_confidentiality_basic:
            return True
        if vr is not None and vr.strip().upper() in PS315_FALLBACK_VRS:
            return True
        normalized = normalize_dicom_tag(tag)
        if normalized in PS315_FALLBACK_TAGS:
            return True
        return normalized in {normalize_dicom_tag(extra) for extra in self.extra_tags}

    def redact_value(
        self,
        value: str | None,
        *,
        tag: str,
        vr: str | None = None,
        ps315_confidentiality_basic: bool = False,
    ) -> tuple[str | None, bool]:
        """Return (serialized_display_value, phi_redacted) for CSV report serialization."""
        if self.should_redact(
            tag=tag,
            vr=vr,
            ps315_confidentiality_basic=ps315_confidentiality_basic,
        ):
            if value is None or value == "":
                return value, False
            return REDACTED_PLACEHOLDER, True
        return value, False
