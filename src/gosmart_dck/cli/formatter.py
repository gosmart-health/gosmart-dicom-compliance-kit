"""Rich terminal formatting for gosmart-dck CLI validation diagnosis summaries."""

from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from gosmart_dck import __version__
from gosmart_dck.core.disclaimers import NON_CLINICAL_NOTICE
from gosmart_dck.model.pixel import DecodeStatus, GateStatus
from gosmart_dck.model.validation import (
    ComplianceStatus,
    FileValidationResult,
    InstanceCsvPaths,
    InstanceStatus,
)

_STATUS_STYLE: dict[InstanceStatus, str] = {
    InstanceStatus.OK: "bold green",
    InstanceStatus.WARN: "bold yellow",
    InstanceStatus.ERROR: "bold red",
}

_PART10_STYLE: dict[str, str] = {
    "PASS": "green",
    "WARN": "yellow",
    "FAIL": "red",
}


def _part10_label(result: FileValidationResult) -> str:
    has_fail = any(f.severity == ComplianceStatus.FAIL for f in result.part10.findings) or (
        not result.part10.valid and not result.part10.findings
    )
    if has_fail:
        return "FAIL"
    if any(f.severity == ComplianceStatus.WARN for f in result.part10.findings):
        return "WARN"
    return "PASS"


def _format_pixel_cell(result: FileValidationResult) -> str:
    summary = result.quality_gate_summary
    if summary.total_evaluated == 0:
        return "N/A"
    return f"G:{summary.good_count} S:{summary.suspect_count} B:{summary.bad_count}"


def _format_uid(uid: str, *, max_len: int = 38) -> str:
    cleaned = uid.strip()
    if not cleaned:
        return "-"
    if len(cleaned) <= max_len:
        return cleaned
    return f"{cleaned[: max_len - 3]}..."


def render_empty_folder_notice(console: Console, *, input_folder: Path, output_dir: Path) -> None:
    """Render a notice when an input folder contains no eligible non-hidden files."""
    console.print(f"[dim]{NON_CLINICAL_NOTICE}[/dim]")
    console.print(
        Panel(
            f"No eligible non-hidden files were found in [bold]{input_folder}[/bold].\n"
            f"Output folder: [bold]{output_dir}[/bold] (no CSV files written).",
            title=f"GoSmart DICOM Compliance Kit v{__version__}",
            border_style="yellow",
        )
    )


def render_diagnosis_summary(
    console: Console,
    *,
    run_id: str,
    input_target: Path,
    output_dir: Path,
    results: Sequence[FileValidationResult],
    written_paths: Sequence[InstanceCsvPaths],
    elapsed_sec: float,
    dictionary_version: str,
    phi_redacted: bool,
    warnings: Sequence[str] = (),
    verbose: bool = False,
) -> None:
    """Render a zero-PHI Rich console summary of validation outcomes and written CSV files."""
    console.print(f"[dim]{NON_CLINICAL_NOTICE}[/dim]")

    ok_count = sum(1 for item in written_paths if item.status == InstanceStatus.OK)
    warn_count = sum(1 for item in written_paths if item.status == InstanceStatus.WARN)
    error_count = sum(1 for item in written_paths if item.status == InstanceStatus.ERROR)
    total_frames = sum(r.quality_gate_summary.total_evaluated for r in results)

    overall_border = "red" if error_count > 0 else ("yellow" if warn_count > 0 else "green")
    header_lines = [
        f"[bold]Run ID:[/bold] {run_id}",
        f"[bold]Input:[/bold] {input_target}",
        f"[bold]Output Folder:[/bold] {output_dir}",
        f"[bold]Dictionary Version:[/bold] {dictionary_version}   "
        f"[bold]PHI Redaction:[/bold] {'ON' if phi_redacted else 'OFF'}   "
        f"[bold]Elapsed:[/bold] {elapsed_sec:.2f}s",
        f"[bold]Files:[/bold] {len(results)}   "
        f"[green]OK: {ok_count}[/green]   "
        f"[yellow]WARN: {warn_count}[/yellow]   "
        f"[red]ERROR: {error_count}[/red]   "
        f"[bold]Frames:[/bold] {total_frames}",
    ]
    console.print(
        Panel(
            "\n".join(header_lines),
            title=f"GoSmart DICOM Compliance Diagnosis (v{__version__})",
            border_style=overall_border,
        )
    )

    if warnings:
        console.print("[bold yellow]Run Warnings:[/bold yellow]")
        for warn in dict.fromkeys(warnings):
            console.print(f"  [yellow]•[/yellow] {warn}")

    table = Table(show_header=True, header_style="bold cyan", expand=False)
    table.add_column("File", overflow="fold")
    table.add_column("SOP Instance UID", overflow="fold")
    table.add_column("Status", justify="center")
    table.add_column("Part-10", justify="center")
    table.add_column("IOD (P/F/U)", justify="right")
    table.add_column("Elem (F/W/U)", justify="right")
    table.add_column("Pixels", justify="right")
    table.add_column("Saved CSVs", overflow="fold")

    for res, paths in zip(results, written_paths, strict=True):
        p10_lbl = _part10_label(res)
        iod_pass = sum(1 for row in res.iod_assessments if row.compliance_status == ComplianceStatus.PASS)
        iod_fail = sum(1 for row in res.iod_assessments if row.compliance_status == ComplianceStatus.FAIL)
        iod_unv = sum(
            1 for row in res.iod_assessments if row.compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED
        )
        elem_fail = sum(1 for row in res.element_assessments if row.compliance_status == ComplianceStatus.FAIL)
        elem_warn = sum(1 for row in res.element_assessments if row.compliance_status == ComplianceStatus.WARN)
        elem_unv = sum(
            1 for row in res.element_assessments if row.compliance_status == ComplianceStatus.CONDITIONAL_UNVERIFIED
        )

        status_text = Text(paths.status.value.upper(), style=_STATUS_STYLE[paths.status])
        p10_text = Text(p10_lbl, style=_PART10_STYLE[p10_lbl])
        csv_pattern = f"{paths.file_stem}.{paths.status.value}.{{iod,element,pixel}}.csv"

        table.add_row(
            res.file_name or paths.file_stem,
            _format_uid(res.sop_instance_uid),
            status_text,
            p10_text,
            f"{iod_pass}/{iod_fail}/{iod_unv}",
            f"{elem_fail}/{elem_warn}/{elem_unv}",
            _format_pixel_cell(res),
            csv_pattern,
        )

    console.print(table)

    # Non-PHI diagnostic findings section for files with warn/error (or all details in --verbose mode)
    _render_findings_section(console, results=results, written_paths=written_paths, verbose=verbose)


def _render_findings_section(
    console: Console,
    *,
    results: Sequence[FileValidationResult],
    written_paths: Sequence[InstanceCsvPaths],
    verbose: bool,
) -> None:
    """Print concise non-PHI diagnostic findings for warned/failed instances."""
    max_items_per_category = 20 if verbose else 5
    finding_blocks: list[tuple[str, InstanceStatus, list[str]]] = []

    for res, paths in zip(results, written_paths, strict=True):
        if paths.status == InstanceStatus.OK and not verbose:
            continue

        lines: list[str] = []
        for p10_finding in res.part10.findings:
            if p10_finding.severity in (ComplianceStatus.FAIL, ComplianceStatus.WARN):
                tag_suffix = f" {p10_finding.tag}" if p10_finding.tag else ""
                lines.append(
                    f"[Part-10 {p10_finding.severity.value}] {p10_finding.code}{tag_suffix}: {p10_finding.detail}"
                )

        bad_iod = [
            row
            for row in res.iod_assessments
            if row.compliance_status in (ComplianceStatus.FAIL, ComplianceStatus.WARN)
        ]
        for row in bad_iod[:max_items_per_category]:
            lines.append(
                f"[IOD {row.compliance_status.value}] {row.container_name} ({row.usage}): {row.finding_detail}"
            )
        if len(bad_iod) > max_items_per_category:
            lines.append(f"... and {len(bad_iod) - max_items_per_category} more IOD findings (see .iod.csv)")

        bad_elem = [
            row
            for row in res.element_assessments
            if row.compliance_status in (ComplianceStatus.FAIL, ComplianceStatus.WARN)
        ]
        for row in bad_elem[:max_items_per_category]:
            codes = ",".join(row.error_codes) if row.error_codes else row.compliance_status.value
            kw = f" {row.keyword}" if row.keyword else ""
            lines.append(
                f"[Element {row.compliance_status.value}] {row.tag}{kw} (Type {row.requirement_type.value}): {codes}"
            )
        if len(bad_elem) > max_items_per_category:
            lines.append(f"... and {len(bad_elem) - max_items_per_category} more element findings (see .element.csv)")

        bad_frames = [
            frame
            for frame in res.frame_assessments
            if frame.decode_status == DecodeStatus.ERROR or frame.gate_status in (GateStatus.BAD, GateStatus.SUSPECT)
        ]
        for frame in bad_frames[:max_items_per_category]:
            defects = ",".join(code.value for code in frame.defect_codes) or frame.gate_status.value
            hint = f" — {frame.remediation_hint}" if frame.remediation_hint else ""
            lines.append(f"[Pixel {frame.gate_status.value}] frame #{frame.frame_index}: {defects}{hint}")
        if len(bad_frames) > max_items_per_category:
            lines.append(f"... and {len(bad_frames) - max_items_per_category} more frame findings (see .pixel.csv)")

        if lines:
            label = res.file_name or paths.file_stem
            finding_blocks.append((label, paths.status, lines))

    if not finding_blocks:
        return

    console.print("\n[bold]Key Diagnostic Findings (non-PHI):[/bold]")
    for label, status, lines in finding_blocks:
        style = _STATUS_STYLE[status]
        console.print(f"  [{style}][{status.value.upper()}][/{style}] [bold]{label}[/bold]")
        for line in lines:
            console.print(f"    • {line}")
