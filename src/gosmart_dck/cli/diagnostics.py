"""Compiler-style diagnostic extraction and formatting (Rich console + plain-text log file)."""

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from rich.console import Console
from rich.markup import escape

from gosmart_dck import __version__
from gosmart_dck.core.disclaimers import NON_CLINICAL_NOTICE
from gosmart_dck.model.pixel import DecodeStatus, DefectCode, FrameAssessment, GateStatus
from gosmart_dck.model.validation import (
    ComplianceStatus,
    DiagnosticSeverity,
    ElementAssessment,
    FileValidationResult,
    InstanceCsvPaths,
    IodAssessment,
    Part10Finding,
    ReferencedModuleInfo,
    UnmappedElementCause,
    UnmappedElementContext,
)

_SEVERITY_CONSOLE_STYLE: dict[DiagnosticSeverity, str] = {
    DiagnosticSeverity.ERROR: "bold red",
    DiagnosticSeverity.WARNING: "bold yellow",
    DiagnosticSeverity.INFO: "bold cyan",
}

_SEVERITY_RANK: dict[DiagnosticSeverity, int] = {
    DiagnosticSeverity.ERROR: 0,
    DiagnosticSeverity.WARNING: 1,
    DiagnosticSeverity.INFO: 2,
}

_ELEMENT_HELP_BY_CODE: dict[str, str] = {
    "MISSING_TYPE_1": (
        "Add this mandatory Type 1 element with a non-empty value conforming to its normative VR and VM."
    ),
    "MISSING_TYPE_1C": ("Populate this Type 1C element because its IOD condition evaluates as met in this dataset."),
    "MISSING_TYPE_2": (
        "Include this Type 2 element in the dataset (an empty/zero-length value is allowed when unknown)."
    ),
    "MISSING_TYPE_2C": (
        "Include this Type 2C element because its IOD condition is met (zero-length is allowed when unknown)."
    ),
    "EMPTY_TYPE_1_VALUE": (
        "Provide a valid non-empty value; Type 1 / active Type 1C elements must not have zero length."
    ),
    "CONDITIONAL_TYPE_1C_EMPTY": (
        "Type 1C attributes cannot be zero-length when their condition is met; populate a valid value or omit the "
        "element if the condition does not apply."
    ),
    "VR_MISMATCH": (
        "Encode the element using one of the normative DICOM PS3.6 VRs expected for this tag and dataset context."
    ),
    "VM_MISMATCH": (
        "Adjust the number of '\\'-delimited values so Value Multiplicity (VM) satisfies the PS3.6 specification."
    ),
    "INVALID_VR_FORMAT": (
        "Fix the element lexical syntax (e.g., DA=YYYYMMDD, TM=HHMMSS.frac, IS/DS numeric form, CS=A-Z0-9_ )."
    ),
    "INVALID_UID_FORMAT": (
        "Use a valid DICOM OID made of dot-separated numeric arcs with no leading zeros on multi-digit arcs."
    ),
    "IS_OUT_OF_RANGE": ("Supply a 32-bit signed integer within [-2147483648, 2147483647]."),
    "MAX_LENGTH_EXCEEDED": (
        "Shorten the value (or each PN component group <= 64 chars) to fit within the DICOM PS3.5 maximum length."
    ),
    "CHARSET_DECODE_ERROR": (
        "Align raw byte encoding with SpecificCharacterSet (0008,0005), e.g., ISO_IR 192 (UTF-8) or ISO_IR 100."
    ),
    "SUSPECT_UR_FORMAT": ("Ensure the UR element contains a valid RFC 3986 URI/URL without whitespace."),
    "ENUMERATED_VALUE_VIOLATION": (
        "Replace the value with one of the strictly enumerated DICOM Enumerated Values listed for this attribute."
    ),
    "NON_STANDARD_DEFINED_TERM": (
        "Prefer a standard DICOM Defined Term from the IOD table unless a vendor-defined term is intentionally "
        "required."
    ),
    "PRIVATE_TAG_UNRESERVED": (
        "Add a Private Creator identification element (gggg,00xx) matching the high byte block (gggg,xxee)."
    ),
    "STANDARD_ELEMENT_NOT_IN_IOD": (
        "Remove this retired or out-of-IOD standard attribute, or verify whether the file uses the intended "
        "SOPClassUID."
    ),
    "INCOMPLETE_CODE_SEQUENCE_ITEM": (
        "Populate CodeValue (0008,0100), CodingSchemeDesignator (0008,0102), and CodeMeaning (0008,0104) in every "
        "Code Sequence item."
    ),
    "CID_CONCEPT_VIOLATION": (
        "Choose a coded concept belonging to the normative non-extensible DICOM Context Group (CID)."
    ),
    "CID_EXTENDED_CONCEPT": (
        "Verify whether the custom coded concept is an intentional extension outside the extensible CID."
    ),
    "PN_TOO_MANY_GROUPS": ("Use at most 3 '='-separated component groups in PN (Alphabetic=Ideographic=Phonetic)."),
    "PN_TOO_MANY_COMPONENTS": (
        "Use at most 5 '^'-separated components per PN group (Family^Given^Middle^Prefix^Suffix)."
    ),
    "PN_MISSING_FULL_NAME": (
        "Under strict PatientName policy, populate both Family Name and Given Name (Family^Given) in group 1."
    ),
    "PN_MISSING_IDEOGRAPHIC_GROUP": (
        "Under strict PatientName policy, include a non-empty Ideographic component group (group 2 after first '=')."
    ),
    "PN_MISSING_PHONETIC_GROUP": (
        "Under strict PatientName policy, include a non-empty Phonetic component group (group 3 after second '=')."
    ),
}

_PART10_HELP_BY_CODE: dict[str, str] = {
    "MISSING_PART10_PREAMBLE": (
        "Re-save as a compliant PS3.10 file with a 128-byte preamble and 'DICM' prefix "
        "(e.g., pydicom.dcmwrite(..., enforce_file_format=True))."
    ),
    "MISSING_FILE_META": (
        "Add a valid Group 0002 File Meta Information header including TransferSyntaxUID and MediaStorage SOP UIDs."
    ),
    "INVALID_DICM_STREAM": ("Verify the file is not truncated or corrupted and can be parsed as a DICOM stream."),
    "META_UID_MISMATCH": (
        "Synchronize File Meta (0002,0002)/(0002,0003) with Dataset SOPClassUID (0008,0016)/SOPInstanceUID (0008,0018)."
    ),
    "MISSING_TRANSFER_SYNTAX_UID": ("Set TransferSyntaxUID (0002,0010) to the encoding UID used for the dataset."),
    "INVALID_TRANSFER_SYNTAX_UID": ("Set TransferSyntaxUID (0002,0010) to a valid DICOM Transfer Syntax UID."),
}

_PIXEL_HELP_BY_CODE: dict[DefectCode, str] = {
    DefectCode.DECODE_FAILURE: (
        "Verify TransferSyntaxUID (0002,0010), PixelData (7FE0,0010) byte length/encapsulation, and image "
        "geometry tags (Rows, Columns, BitsAllocated, SamplesPerPixel)."
    ),
    DefectCode.DIMENSION_MISMATCH: (
        "Align Rows (0028,0010), Columns (0028,0011), NumberOfFrames (0028,0008), and PixelData dimensions."
    ),
    DefectCode.ALL_BLACK: (
        "Inspect acquisition/export pipeline: all pixels are zero/minimum intensity (check dropout or bit-shift error)."
    ),
    DefectCode.ALL_WHITE: ("Inspect acquisition/rescale parameters: all pixels are saturated at maximum intensity."),
    DefectCode.UNIFORM_GRAY: ("Verify frame content: pixels have zero dynamic range (constant intensity frame)."),
    DefectCode.WHITE_NOISE: (
        "Check TransferSyntaxUID endianness, PhotometricInterpretation, or compression corruption causing noise."
    ),
    DefectCode.HORIZONTAL_SYNC_ERROR: (
        "Verify Columns (0028,0011) stride alignment and planar/interleaving parameters."
    ),
    DefectCode.PLANAR_CONFIG_MISMATCH: (
        "Align PlanarConfiguration (0028,0006) with the actual interleaved vs. planar PixelData layout."
    ),
    DefectCode.BOUNDARY_AIR_SLICE: (
        "Benign leading/trailing edge air slice detected in a volumetric series; "
        "confirm anatomical FOV coverage if unexpected."
    ),
}


@dataclass(frozen=True, slots=True)
class CompilerDiagnostic:
    """Zero-PHI compiler-style diagnostic item derived from a validation stage finding."""

    severity: DiagnosticSeverity
    code: str
    headline: str
    file_name: str
    stage: str
    location: str
    expected: str = ""
    actual: str = ""
    reason: str = ""
    help_text: str = ""


def format_dictionary_unavailable_diagnostic(detail: str, *, dictionary_url: str) -> str:
    """Format a fail-fast compiler-style diagnostic string when the GoSmart Dictionary Service is unreachable."""
    lines = [
        "error[DICTIONARY_SERVICE_UNAVAILABLE]: GoSmart Dictionary Service is required and unreachable",
        f"  --> GoSmart Dictionary Service ({dictionary_url})",
        f"   | actual: {detail}",
        "   = help: Start or reach the GoSmart Dictionary Service, or configure "
        "GOSMART_DCK_DICTIONARY_BASE_URL / --dictionary-url.",
    ]
    return "\n".join(lines)


def _part10_to_diagnostic(file_name: str, finding: Part10Finding) -> CompilerDiagnostic:
    sev = DiagnosticSeverity.ERROR if finding.severity == ComplianceStatus.FAIL else DiagnosticSeverity.WARNING
    tag_part = f" :: {finding.tag}" if finding.tag else ""
    help_text = _PART10_HELP_BY_CODE.get(
        finding.code,
        "Ensure the file conforms to DICOM PS3.10 File Meta Information and framing rules.",
    )
    return CompilerDiagnostic(
        severity=sev,
        code=finding.code,
        headline=finding.detail,
        file_name=file_name,
        stage="Stage 1 (Part-10)",
        location=f"{file_name} :: Stage 1 (Part-10){tag_part}",
        expected="Valid DICOM PS3.10 128-byte preamble, 'DICM' prefix, and consistent Group 0002 meta header",
        actual=finding.detail,
        help_text=help_text,
    )


def _iod_to_diagnostic(file_name: str, row: IodAssessment) -> CompilerDiagnostic:
    sev = DiagnosticSeverity.ERROR if row.compliance_status == ComplianceStatus.FAIL else DiagnosticSeverity.WARNING
    if row.compliance_status == ComplianceStatus.FAIL:
        if row.ciod_name in ("UNRECOGNIZED_SOP_CLASS", "UNKNOWN"):
            code = row.ciod_name
            headline = row.finding_detail or f"Unrecognized SOPClassUID '{row.sop_class_uid}'"
            help_text = (
                "Verify (0008,0016) SOPClassUID is a valid DICOM Storage SOP Class registered in the dictionary."
            )
        else:
            code = "MISSING_MANDATORY_MODULE" if row.usage == "M" else "CONDITIONAL_MODULE_VIOLATION"
            headline = f"Missing required {row.container_type.value.lower()} '{row.container_name}' (usage={row.usage})"
            help_text = (
                f"Populate mandatory attributes defined in '{row.container_name}', or verify SOPClassUID matches "
                "the dataset modality."
            )
    else:
        code = "UNKNOWN_CIOD" if "unknown" in row.container_name.lower() else "IOD_WARNING"
        headline = f"IOD {row.container_name}: {row.finding_detail or 'compliance warning'}"
        help_text = "Verify SOPClassUID (0008,0016) is supported by the active GoSmart Dictionary Service catalog."

    ciod_label = row.ciod_name or row.sop_class_uid or "CIOD"
    return CompilerDiagnostic(
        severity=sev,
        code=code,
        headline=headline,
        file_name=file_name,
        stage="Stage 2 (IOD)",
        location=f"{file_name} :: Stage 2 (IOD) :: {ciod_label} :: {row.container_name}",
        expected=f"{row.container_name} ({row.container_type.value}, usage={row.usage}) present",
        actual=row.finding_detail or ("Absent from dataset" if not row.present else "Present"),
        help_text=help_text,
    )


def _safe_actual_summary(row: ElementAssessment) -> str:
    if not row.present:
        return "Absent from dataset"
    if row.value_byte_length == 0:
        return f"Present with empty value (VR={row.actual_vr or '-'}, VM=0, bytes=0)"
    # Strictly avoid printing raw PatientName or PS3.15 PHI values in compiler diagnostics
    if row.phi_redacted or row.tag == "(0010,0010)" or row.actual_vr == "PN":
        return (
            f"Present (VR={row.actual_vr or '-'}, VM={row.actual_vm if row.actual_vm is not None else '-'}, "
            f"bytes={row.value_byte_length or 0}, value=[REDACTED])"
        )
    detail = row.finding_detail.strip()
    if detail:
        return detail
    return f"Present (VR={row.actual_vr or '-'}, VM={row.actual_vm if row.actual_vm is not None else '-'})"


def _safe_unmapped_actual_summary(row: ElementAssessment) -> str:
    if not row.present:
        return "Absent from dataset"
    if row.value_byte_length == 0:
        return f"Present with empty value (VR={row.actual_vr or '-'}, VM=0, bytes=0)"
    if row.phi_redacted or row.tag == "(0010,0010)" or row.actual_vr == "PN":
        return (
            f"Present (VR={row.actual_vr or '-'}, VM={row.actual_vm if row.actual_vm is not None else '-'}, "
            f"bytes={row.value_byte_length or 0}, value=[REDACTED])"
        )
    return (
        f"Present (VR={row.actual_vr or '-'}, VM={row.actual_vm if row.actual_vm is not None else '-'}, "
        f"bytes={row.value_byte_length or 0})"
    )


def _ret_label(flag: bool | None) -> str:
    if flag is True:
        return "yes"
    if flag is False:
        return "no"
    return "unknown"


def _format_ref_modules(
    modules: Sequence[ReferencedModuleInfo],
    *,
    max_items: int,
    include_retirement: bool = False,
) -> str:
    if not modules:
        return ""
    shown = modules[:max_items]
    parts: list[str] = []
    for mod in shown:
        if include_retirement:
            parts.append(f"'{mod.module_name}' (retired={_ret_label(mod.is_retired)})")
        else:
            parts.append(mod.module_name)
    text = ", ".join(parts)
    remaining = len(modules) - len(shown)
    if remaining > 0:
        text = f"{text} (+{remaining} more)"
    return text


def _format_unmapped_diagnostic(
    row: ElementAssessment,
    ctx: UnmappedElementContext,
) -> tuple[str, str, str, str]:
    """Return zero-PHI (headline, expected_prefix, reason, help_text) for STANDARD_ELEMENT_NOT_IN_IOD."""
    kw_suffix = f" {row.keyword}" if row.keyword else ""
    ciod_short = f"CIOD '{ctx.ciod_name}'" if ctx.ciod_name else "active CIOD"
    if ctx.ciod_name and ctx.sop_class_uid:
        ciod_full = f"CIOD '{ctx.ciod_name}' ({ctx.sop_class_uid})"
        expected_prefix = (
            f"Type {row.requirement_type.value} (not in active CIOD '{ctx.ciod_name}' [{ctx.sop_class_uid}])"
        )
    elif ctx.ciod_name:
        ciod_full = f"CIOD '{ctx.ciod_name}'"
        expected_prefix = f"Type {row.requirement_type.value} (not in active CIOD '{ctx.ciod_name}')"
    else:
        ciod_full = f"CIOD ({ctx.sop_class_uid})" if ctx.sop_class_uid else "active CIOD"
        expected_prefix = f"Type {row.requirement_type.value}"

    if ctx.ciod_retired:
        ciod_full = f"{ciod_full} [retired CIOD]"

    attr_ret = _ret_label(ctx.attribute_retired)
    mod_short = _format_ref_modules(ctx.referenced_modules, max_items=3)
    mods_with_ret = _format_ref_modules(ctx.referenced_modules, max_items=5, include_retirement=True)

    if ctx.cause == UnmappedElementCause.INACTIVE_CONDITIONAL_MODULE:
        mod_name = ctx.inactive_ciod_module_name or "Conditional module"
        cond_val = ctx.inactive_ciod_module_condition_eval.value
        mod_ret = _ret_label(ctx.referenced_module_retired)
        headline = (
            f"Conditional-module element {row.tag}{kw_suffix} "
            f"(module: {mod_name}, condition={cond_val}) not active in {ciod_short}"
        )
        reason = (
            f"Attribute belongs to Conditional ({ctx.inactive_ciod_module_usage or 'C'}) module '{mod_name}' "
            f"(module retired={mod_ret}; attribute retired={attr_ret}) of active {ciod_full}, "
            f"but its module condition evaluated {cond_val}."
        )
        help_text = (
            f"Remove this attribute when Conditional module '{mod_name}' does not apply, or ensure the dataset "
            f"satisfies the module's inclusion condition in {ciod_short}."
        )
    elif ctx.cause == UnmappedElementCause.RETIRED_ATTRIBUTE:
        if ctx.referenced_modules:
            headline = f"Retired standard element {row.tag}{kw_suffix} (module: {mod_short}) not in {ciod_short}"
            if len(ctx.referenced_modules) == 1:
                m = ctx.referenced_modules[0]
                reason = (
                    f"Attribute is retired in DICOM PS3.6 (attribute retired=yes); referenced module "
                    f"'{m.module_name}' (module retired={_ret_label(m.is_retired)}); not part of active {ciod_full}."
                )
            else:
                reason = (
                    f"Attribute is retired in DICOM PS3.6 (attribute retired=yes); referenced modules: "
                    f"{mods_with_ret}; not part of active {ciod_full}."
                )
        else:
            headline = f"Retired standard element {row.tag}{kw_suffix} not in {ciod_short}"
            reason = (
                f"Attribute is retired in DICOM PS3.6 (attribute retired=yes) and is not part of active "
                f"{ciod_full} (no active defining module in Dictionary Service)."
            )
        help_text = (
            f"Remove this retired DICOM PS3.6 attribute or migrate to its current replacement defined for {ciod_short}."
        )
    elif ctx.cause == UnmappedElementCause.RETIRED_MODULE:
        headline = f"Retired-module standard element {row.tag}{kw_suffix} (module: {mod_short}) not in {ciod_short}"
        if len(ctx.referenced_modules) == 1:
            m = ctx.referenced_modules[0]
            reason = (
                f"Attribute (attribute retired={attr_ret}) belongs to retired DICOM module '{m.module_name}' "
                f"(module retired=yes), which is not a module of {ciod_full}."
            )
        else:
            reason = (
                f"Attribute (attribute retired={attr_ret}) belongs to retired DICOM modules {mods_with_ret}, "
                f"none of which are modules of {ciod_full}."
            )
        help_text = (
            f"Remove attributes from retired module '{mod_short}' or migrate to its replacement module in {ciod_short}."
        )
    elif ctx.cause == UnmappedElementCause.OUT_OF_IOD_MODULE:
        headline = f"Out-of-IOD standard element {row.tag}{kw_suffix} (module: {mod_short}) not in {ciod_short}"
        if len(ctx.referenced_modules) == 1:
            m = ctx.referenced_modules[0]
            placement = (
                f"which is not permitted at path '{row.attribute_path}' in {ciod_full}"
                if ctx.in_ciod_at_other_path
                else f"which is not a module of {ciod_full}"
            )
            reason = (
                f"Active PS3.6 attribute (attribute retired={attr_ret}) belongs to module '{m.module_name}' "
                f"(module retired={_ret_label(m.is_retired)}), {placement}."
            )
        else:
            placement = (
                f"not permitted at path '{row.attribute_path}' in {ciod_full}"
                if ctx.in_ciod_at_other_path
                else f"none of which are modules of {ciod_full}"
            )
            reason = (
                f"Active PS3.6 attribute (attribute retired={attr_ret}) belongs to modules {mods_with_ret}; "
                f"{placement}."
            )
        if ctx.in_ciod_at_other_path:
            help_text = (
                f"Move this attribute to its normative sequence path within '{mod_short}' for {ciod_short}, "
                f"or remove it from path '{row.attribute_path}'."
            )
        elif ctx.sop_class_uid:
            help_text = (
                f"Remove this out-of-IOD attribute from module '{mod_short}' if not needed in {ciod_short}, "
                f"or verify whether SOPClassUID '{ctx.sop_class_uid}' is intended."
            )
        else:
            help_text = (
                f"Remove this out-of-IOD attribute from module '{mod_short}' if not needed in {ciod_short}, "
                "or verify whether SOPClassUID is intended."
            )
    elif ctx.cause == UnmappedElementCause.OUT_OF_IOD_UNKNOWN_MODULE:
        headline = f"Out-of-IOD standard element {row.tag}{kw_suffix} not in {ciod_short}"
        reason = (
            f"Active PS3.6 attribute (attribute retired=no) is not defined in any active module of {ciod_full}; "
            "defining module & module retirement status not provided by Dictionary Service."
        )
        if ctx.sop_class_uid and ctx.ciod_name:
            help_text = (
                f"Verify whether SOPClassUID '{ctx.sop_class_uid}' ('{ctx.ciod_name}') is intended, or remove this "
                "out-of-IOD attribute (the attribute is not retired in PS3.6)."
            )
        else:
            help_text = (
                "Verify whether the file uses the intended SOPClassUID, or remove this out-of-IOD attribute "
                "(the attribute is not retired in PS3.6)."
            )
    else:
        headline = f"Unmapped standard element {row.tag}{kw_suffix} not in {ciod_short}"
        reason = (
            f"Standard element is not part of active {ciod_full}; "
            "attribute and defining module retirement status could not be determined."
        )
        help_text = _ELEMENT_HELP_BY_CODE["STANDARD_ELEMENT_NOT_IN_IOD"]

    extra_codes = [c for c in row.error_codes if c != "STANDARD_ELEMENT_NOT_IN_IOD"]
    if extra_codes:
        headline = f"{headline} (+ {', '.join(extra_codes)})"

    return headline, expected_prefix, reason, help_text


def _element_to_diagnostic(file_name: str, row: ElementAssessment) -> CompilerDiagnostic:
    sev = DiagnosticSeverity.ERROR if row.compliance_status == ComplianceStatus.FAIL else DiagnosticSeverity.WARNING
    primary_code = row.error_codes[0] if row.error_codes else f"ELEMENT_{row.compliance_status.value}"
    kw_suffix = f" {row.keyword}" if row.keyword else ""

    if primary_code == "STANDARD_ELEMENT_NOT_IN_IOD" and row.unmapped_context is not None:
        headline, expected_prefix, reason, unmapped_help = _format_unmapped_diagnostic(row, row.unmapped_context)
        expected_parts = [expected_prefix]
        if row.expected_vr:
            expected_parts.append(f"VR={row.expected_vr}")
        if row.expected_vm:
            expected_parts.append(f"VM={row.expected_vm}")

        help_items: list[str] = [unmapped_help]
        for code in row.error_codes:
            if code == "STANDARD_ELEMENT_NOT_IN_IOD":
                continue
            hint = _ELEMENT_HELP_BY_CODE.get(code)
            if hint and hint not in help_items:
                help_items.append(hint)

        return CompilerDiagnostic(
            severity=sev,
            code=primary_code,
            headline=headline,
            file_name=file_name,
            stage="Stage 3 (Element)",
            location=(
                f"{file_name} :: Stage 3 (Element) :: {row.module_or_macro or 'Dataset'} :: {row.attribute_path}"
            ),
            expected=", ".join(expected_parts),
            actual=_safe_unmapped_actual_summary(row),
            reason=reason,
            help_text=" ".join(help_items),
        )

    headline = f"Element {row.tag}{kw_suffix} ({row.module_or_macro or 'Dataset'})"
    if primary_code.startswith("MISSING_"):
        headline = f"Missing {row.requirement_type.value} element {row.tag}{kw_suffix}"
    elif primary_code == "VR_MISMATCH":
        headline = f"VR mismatch on {row.tag}{kw_suffix}: got '{row.actual_vr}', expected '{row.expected_vr or '?'}'"
    elif primary_code == "VM_MISMATCH":
        headline = f"VM mismatch on {row.tag}{kw_suffix}: got VM={row.actual_vm}, expected '{row.expected_vm or '?'}'"
    elif row.error_codes:
        headline = f"{', '.join(row.error_codes)} on {row.tag}{kw_suffix}"

    expected_parts = [f"Type {row.requirement_type.value}"]
    if row.expected_vr:
        expected_parts.append(f"VR={row.expected_vr}")
    if row.expected_vm:
        expected_parts.append(f"VM={row.expected_vm}")

    help_items = []
    for code in row.error_codes:
        hint = _ELEMENT_HELP_BY_CODE.get(code)
        if hint and hint not in help_items:
            help_items.append(hint)
    if not help_items:
        help_items.append(f"Review attribute {row.tag}{kw_suffix} against {row.module_or_macro or 'active CIOD'}.")

    return CompilerDiagnostic(
        severity=sev,
        code=primary_code,
        headline=headline,
        file_name=file_name,
        stage="Stage 3 (Element)",
        location=(f"{file_name} :: Stage 3 (Element) :: {row.module_or_macro or 'Dataset'} :: {row.attribute_path}"),
        expected=", ".join(expected_parts),
        actual=_safe_actual_summary(row),
        help_text=" ".join(help_items),
    )


def _frame_to_diagnostic(file_name: str, frame: FrameAssessment) -> CompilerDiagnostic:
    is_error = frame.decode_status == DecodeStatus.ERROR or frame.gate_status == GateStatus.BAD
    sev = DiagnosticSeverity.ERROR if is_error else DiagnosticSeverity.WARNING
    primary_code = (
        frame.defect_codes[0].value
        if frame.defect_codes
        else ("DECODE_FAILURE" if frame.decode_status == DecodeStatus.ERROR else f"PIXEL_{frame.gate_status.value}")
    )
    defect_summary = ", ".join(c.value for c in frame.defect_codes) or frame.gate_status.value
    headline = f"Pixel gate {frame.gate_status.value} on frame #{frame.frame_index}: {defect_summary}"

    is_mono1 = frame.photometric_interpretation.strip().upper() == "MONOCHROME1"
    is_boundary_suspect = (
        frame.gate_status == GateStatus.SUSPECT and DefectCode.BOUNDARY_AIR_SLICE in frame.defect_codes
    )
    help_parts: list[str] = []
    if frame.remediation_hint:
        help_parts.append(frame.remediation_hint)
    for defect in frame.defect_codes:
        if is_boundary_suspect and help_parts:
            continue
        if defect == DefectCode.BOUNDARY_AIR_SLICE and help_parts:
            continue
        if is_mono1 and defect == DefectCode.ALL_BLACK:
            static_hint: str | None = (
                "Inspect acquisition/export pipeline: all pixels are at maximum stored intensity under "
                "MONOCHROME1 (inverted polarity renders black)."
            )
        elif is_mono1 and defect == DefectCode.ALL_WHITE:
            static_hint = (
                "Inspect acquisition/rescale parameters: all pixels are at minimum stored intensity under "
                "MONOCHROME1 (inverted polarity renders white)."
            )
        else:
            static_hint = _PIXEL_HELP_BY_CODE.get(defect)
        if static_hint and static_hint not in help_parts:
            help_parts.append(static_hint)
    if not help_parts:
        help_parts.append(
            "Inspect decoded pixel array statistics, TransferSyntaxUID, and DICOM pixel header attributes."
        )

    bits_label = frame.bits_stored if frame.bits_stored is not None else frame.bits_allocated
    metric_bits: list[str] = [
        f"decode={frame.decode_status.value}",
        f"gate={frame.gate_status.value}",
        f"size={frame.rows}x{frame.columns}",
        f"bits={bits_label}",
        f"photometric={frame.photometric_interpretation}",
    ]
    if frame.metrics.lag1_corr is not None:
        metric_bits.append(f"lag1_corr={frame.metrics.lag1_corr:.3f}")
    if frame.series_context_note:
        metric_bits.append(frame.series_context_note)

    return CompilerDiagnostic(
        severity=sev,
        code=primary_code,
        headline=headline,
        file_name=file_name,
        stage="Stage 4 (Pixel Gate)",
        location=f"{file_name} :: Stage 4 (Pixel Gate) :: frame #{frame.frame_index}",
        expected="DecodeStatus=OK and non-degenerate diagnostic frame (GateStatus=GOOD)",
        actual="; ".join(metric_bits),
        help_text=" ".join(help_parts),
    )


def extract_diagnostics(
    results: Sequence[FileValidationResult],
    written_paths: Sequence[InstanceCsvPaths] | None = None,
) -> tuple[CompilerDiagnostic, ...]:
    """Extract ordered zero-PHI compiler-style diagnostics from validation results."""
    diagnostics: list[CompilerDiagnostic] = []

    for idx, res in enumerate(results):
        fallback_stem = written_paths[idx].file_stem if written_paths and idx < len(written_paths) else f"file_{idx}"
        file_label = res.file_name or fallback_stem

        for finding in res.part10.findings:
            if finding.severity in (ComplianceStatus.FAIL, ComplianceStatus.WARN):
                diagnostics.append(_part10_to_diagnostic(file_label, finding))

        for iod_row in res.iod_assessments:
            if iod_row.compliance_status in (ComplianceStatus.FAIL, ComplianceStatus.WARN):
                diagnostics.append(_iod_to_diagnostic(file_label, iod_row))

        for elem_row in res.element_assessments:
            if elem_row.compliance_status in (ComplianceStatus.FAIL, ComplianceStatus.WARN):
                diagnostics.append(_element_to_diagnostic(file_label, elem_row))

        for frame in res.frame_assessments:
            if frame.decode_status == DecodeStatus.ERROR or frame.gate_status in (GateStatus.BAD, GateStatus.SUSPECT):
                diagnostics.append(_frame_to_diagnostic(file_label, frame))

        for notice in res.info_notices:
            diagnostics.append(
                CompilerDiagnostic(
                    severity=notice.severity,
                    code=notice.code,
                    headline=notice.detail,
                    file_name=file_label,
                    stage=notice.stage,
                    location=f"{file_label} :: {notice.stage} :: {notice.tag} {notice.keyword}".strip(),
                    expected="",
                    actual="",
                    help_text=notice.help_text,
                )
            )

    def _priority_tier(diag: CompilerDiagnostic) -> int:
        if diag.severity == DiagnosticSeverity.ERROR:
            return 0
        if diag.severity == DiagnosticSeverity.WARNING:
            return 2 if diag.code == "STANDARD_ELEMENT_NOT_IN_IOD" else 1
        return 3

    diagnostics.sort(
        key=lambda d: (
            _priority_tier(d),
            _SEVERITY_RANK[d.severity],
            d.file_name,
            d.stage,
            d.code,
            d.location,
        )
    )
    return tuple(diagnostics)


def render_diagnostic_plain_lines(diag: CompilerDiagnostic) -> list[str]:
    """Render one compiler-style diagnostic as plain-text lines (zero ANSI escapes)."""
    lines = [
        f"{diag.severity.value}[{diag.code}]: {diag.headline}",
        f"  --> {diag.location}",
    ]
    if diag.expected:
        lines.append(f"   | expected: {diag.expected}")
    if diag.actual:
        lines.append(f"   |   actual: {diag.actual}")
    if diag.reason:
        lines.append(f"   |   reason: {diag.reason}")
    if diag.help_text:
        lines.append(f"   = help: {diag.help_text}")
    return lines


def render_compiler_diagnostics_console(
    console: Console,
    *,
    diagnostics: Sequence[CompilerDiagnostic],
    diagnostic_log_path: Path,
    verbose: bool,
) -> None:
    """Print colorized Rust/GCC-style compiler diagnostics to the Rich console."""
    if not diagnostics:
        console.print(f"[dim]Diagnostics log written to: {escape(str(diagnostic_log_path))}[/dim]")
        return

    console.print("\n[bold]Compiler-Style Diagnostics (non-PHI):[/bold]")
    limit = len(diagnostics) if verbose else 12
    if verbose or len(diagnostics) <= limit:
        shown = list(diagnostics)
        omitted = 0
    else:
        non_info = [d for d in diagnostics if d.severity != DiagnosticSeverity.INFO]
        info_diags = [d for d in diagnostics if d.severity == DiagnosticSeverity.INFO]
        non_info_shown = non_info[:limit]
        shown = [*non_info_shown, *info_diags]
        omitted = len(non_info) - len(non_info_shown)

    for diag in shown:
        style = _SEVERITY_CONSOLE_STYLE[diag.severity]
        console.print(f"[{style}]{diag.severity.value}[{escape(diag.code)}][/{style}]: {escape(diag.headline)}")
        console.print(f"  [cyan]-->[/cyan] {escape(diag.location)}")
        if diag.expected:
            console.print(f"   [dim]|[/dim] expected: {escape(diag.expected)}")
        if diag.actual:
            console.print(f"   [dim]|[/dim]   actual: {escape(diag.actual)}")
        if diag.reason:
            console.print(f"   [dim]|[/dim]   reason: {escape(diag.reason)}")
        if diag.help_text:
            console.print(f"   [green]= help:[/green] {escape(diag.help_text)}")

    if omitted > 0:
        console.print(
            f"[dim]... and {omitted} more diagnostics omitted from console "
            "(re-run with --verbose or inspect log).[/dim]"
        )

    console.print(f"[dim]Full diagnostic log: {escape(str(diagnostic_log_path))}[/dim]")


def render_diagnostic_log_text(
    *,
    run_id: str,
    input_target: Path,
    dictionary_version: str,
    patient_name_policy: str,
    diagnostics: Sequence[CompilerDiagnostic],
) -> str:
    """Build complete deterministic plain-text compiler diagnostic log contents."""
    err_count = sum(1 for d in diagnostics if d.severity == DiagnosticSeverity.ERROR)
    warn_count = sum(1 for d in diagnostics if d.severity == DiagnosticSeverity.WARNING)
    info_count = sum(1 for d in diagnostics if d.severity == DiagnosticSeverity.INFO)

    header = [
        f"GoSmart DICOM Compliance Kit v{__version__} — Diagnostic Log",
        NON_CLINICAL_NOTICE,
        f"Generated At: {datetime.now(UTC).isoformat()}",
        f"Run ID: {run_id}",
        f"Input Target: {input_target}",
        f"Dictionary Version: {dictionary_version}",
        f"PatientName Policy: {patient_name_policy}",
        f"Summary: error={err_count}, warning={warn_count}, info={info_count}",
        "=" * 80,
    ]
    if not diagnostics:
        header.append("No errors, warnings, or informational notices emitted.")
        return "\n".join(header) + "\n"

    body: list[str] = []
    for diag in diagnostics:
        body.extend(render_diagnostic_plain_lines(diag))
        body.append("")
    return "\n".join([*header, "", *body])


def write_diagnostic_log_file(
    log_path: Path,
    *,
    run_id: str,
    input_target: Path,
    dictionary_version: str,
    patient_name_policy: str,
    diagnostics: Sequence[CompilerDiagnostic],
) -> Path:
    """Atomically write plain-text compiler diagnostics to log_path and return resolved path."""
    resolved = log_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    content = render_diagnostic_log_text(
        run_id=run_id,
        input_target=input_target,
        dictionary_version=dictionary_version,
        patient_name_policy=patient_name_policy,
        diagnostics=diagnostics,
    )
    fd, tmp_name = tempfile.mkstemp(prefix=".gosmart_diag_", suffix=".tmp", dir=str(resolved.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, resolved)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return resolved
