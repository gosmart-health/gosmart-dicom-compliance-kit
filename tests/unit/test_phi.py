"""Unit tests for gosmart_dck.core.phi (PS3.15 Basic Profile redaction)."""

from gosmart_dck.core.phi import REDACTED_PLACEHOLDER, PhiRedactor, normalize_dicom_tag


def test_normalize_dicom_tag_variants() -> None:
    assert normalize_dicom_tag("(0010,0010)") == "00100010"
    assert normalize_dicom_tag("0010, 0020") == "00100020"
    assert normalize_dicom_tag("0x00080050") == "00080050"
    assert normalize_dicom_tag("001021b0") == "001021B0"


def test_phi_redactor_masks_ps315_tags_pn_vr_and_dictionary_flags() -> None:
    redactor = PhiRedactor(enabled=True)

    # Built-in fallback tag (PatientName)
    display_val, redacted = redactor.redact_value("DOE^SYNTHETIC", tag="(0010,0010)", vr="PN")
    assert display_val == REDACTED_PLACEHOLDER
    assert redacted is True

    # Unknown tag with PN VR
    display_val, redacted = redactor.redact_value("SMITH^TEST", tag="00990010", vr="PN")
    assert display_val == REDACTED_PLACEHOLDER
    assert redacted is True

    # Non-fallback tag explicitly marked by Dictionary Service PS3.15 flag
    display_val, redacted = redactor.redact_value(
        "ACME CLINIC", tag="00080070", vr="LO", ps315_confidentiality_basic=True
    )
    assert display_val == REDACTED_PLACEHOLDER
    assert redacted is True

    # Non-PHI technical tag (Modality)
    display_val, redacted = redactor.redact_value("CT", tag="00080060", vr="CS", ps315_confidentiality_basic=False)
    assert display_val == "CT"
    assert redacted is False

    # Empty values are not replaced with placeholder
    display_val, redacted = redactor.redact_value("", tag="00100010", vr="PN")
    assert display_val == ""
    assert redacted is False


def test_phi_redactor_disabled_passes_values_through() -> None:
    redactor = PhiRedactor(enabled=False)
    display_val, redacted = redactor.redact_value(
        "DOE^SYNTHETIC", tag="00100010", vr="PN", ps315_confidentiality_basic=True
    )
    assert display_val == "DOE^SYNTHETIC"
    assert redacted is False
