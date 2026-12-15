"""Rich terminal formatting for gosmart-dck CLI validation diagnosis summaries."""

from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from gosmart_dck import __version__
from gosmart_dck.cli.diagnostics import (
    CompilerDiagnostic,
    extract_diagnostics,
    render_compiler_diagnostics_console,
)
from gosmart_dck.core.disclaimers import NON_CLINICAL_NOTICE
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


def _format_pixel_cell(result: FileValidationResult) -> Text:
    summary = result.quality_gate_summary
    if summary.total_evaluated == 0:
        return Text("N/A", style="dim")
    cell = Text()
    cell.append(f"G:{summary.good_count}", style="green" if summary.good_count else "")
    cell.append(" ")
    cell.append(f"S:{summary.suspect_count}", style="bold yellow" if summary.suspect_count else "")
    cell.append(" ")
    cell.append(f"B:{summary.bad_count}", style="bold red" if summary.bad_count else "")
    return cell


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
    patient_name_policy: str = "standard",
    diagnostic_log_path: Path | None = None,
    diagnostics: Sequence[CompilerDiagnostic] | None = None,
) -> None:
    """Render a zero-PHI Rich console summary of validation outcomes, written CSV files, and compiler diagnostics."""
    console.print(f"[dim]{NON_CLINICAL_NOTICE}[/dim]")

    ok_count = sum(1 for item in written_paths if item.status == InstanceStatus.OK)
    warn_count = sum(1 for item in written_paths if item.status == InstanceStatus.WARN)
    error_count = sum(1 for item in written_paths if item.status == InstanceStatus.ERROR)
    total_frames = sum(r.quality_gate_summary.total_evaluated for r in results)
    good_frames = sum(r.quality_gate_summary.good_count for r in results)
    suspect_frames = sum(r.quality_gate_summary.suspect_count for r in results)
    bad_frames = sum(r.quality_gate_summary.bad_count for r in results)

    frames_summary = f"[bold]Frames:[/bold] {total_frames}"
    if total_frames > 0:
        suspect_part = f"[bold yellow]S:{suspect_frames}[/bold yellow]" if suspect_frames else f"S:{suspect_frames}"
        bad_part = f"[bold red]B:{bad_frames}[/bold red]" if bad_frames else f"B:{bad_frames}"
        frames_summary += f" ([green]G:{good_frames}[/green] {suspect_part} {bad_part})"

    overall_border = "red" if error_count > 0 else ("yellow" if warn_count > 0 else "green")
    header_lines = [
        f"[bold]Run ID:[/bold] {run_id}",
        f"[bold]Input:[/bold] {input_target}",
        f"[bold]Output Folder:[/bold] {output_dir}",
        f"[bold]Dictionary Version:[/bold] {dictionary_version}   "
        f"[bold]PatientName Policy:[/bold] {patient_name_policy}   "
        f"[bold]PHI Redaction:[/bold] {'ON' if phi_redacted else 'OFF'}   "
        f"[bold]Elapsed:[/bold] {elapsed_sec:.2f}s",
        f"[bold]Files:[/bold] {len(results)}   "
        f"[green]OK: {ok_count}[/green]   "
        f"[yellow]WARN: {warn_count}[/yellow]   "
        f"[red]ERROR: {error_count}[/red]   "
        f"{frames_summary}",
    ]
    if diagnostic_log_path is not None:
        header_lines.append(f"[bold]Diagnostic Log:[/bold] {diagnostic_log_path}")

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

    diag_items = diagnostics if diagnostics is not None else extract_diagnostics(results, written_paths)
    effective_log_path = diagnostic_log_path or (output_dir / "gosmart_dck_diagnostics.log")
    render_compiler_diagnostics_console(
        console,
        diagnostics=diag_items,
        diagnostic_log_path=effective_log_path,
        verbose=verbose,
    )
