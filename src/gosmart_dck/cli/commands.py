"""Typer CLI application entrypoint for GoSmart DICOM Compliance Kit."""

import logging
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from gosmart_dck import __version__
from gosmart_dck.cli.diagnostics import (
    extract_diagnostics,
    format_dictionary_unavailable_diagnostic,
    write_diagnostic_log_file,
)
from gosmart_dck.cli.formatter import render_diagnosis_summary, render_empty_folder_notice
from gosmart_dck.core.config import PatientNamePolicy, Settings, get_settings
from gosmart_dck.core.exceptions import DictionaryServiceError
from gosmart_dck.model.validation import (
    FileValidationResult,
    InstanceCsvPaths,
    InstanceStatus,
    ValidationOptions,
)
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.report_service import CsvReportWriterService, classify_file_status

app = typer.Typer(
    name="gosmart-dck",
    help="GoSmart DICOM Compliance Kit — validate DICOM files and folders from the command line.",
    add_completion=False,
    no_args_is_help=False,
)


def _version_callback(show_version: bool) -> None:
    if show_version:
        typer.echo(f"gosmart-dck {__version__}")
        raise typer.Exit(code=0)


def _quiet_cli_loggers(*, verbose: bool) -> None:
    """Keep stdout clean for Rich diagnosis output by suppressing noisy library loggers."""
    level = logging.INFO if verbose else logging.WARNING
    for logger_name in ("httpx", "httpcore", "pydicom"):
        logging.getLogger(logger_name).setLevel(level)


def execute_cli_validation(
    *,
    input_file: Path | None = None,
    input_folder: Path | None = None,
    output_folder: Path | None = None,
    diagnostic_log: Path | None = None,
    recursive: bool = True,
    redact_phi: bool | None = None,
    evaluate_pixels: bool = True,
    dictionary_url: str | None = None,
    patient_name_policy: PatientNamePolicy | None = None,
    verbose: bool = False,
    settings: Settings | None = None,
    validator: ComplianceValidator | None = None,
    report_writer: CsvReportWriterService | None = None,
    console: Console | None = None,
    err_console: Console | None = None,
) -> int:
    """Execute CLI DICOM validation, write per-instance CSVs + diagnostic log, and return exit code.

    Exit codes:
    - ``0``: Validation completed with no ``error`` files (all ``ok``/``warn``, or empty folder).
    - ``1``: Validation completed with ``error`` files or mandatory Dictionary Service was unreachable.
    - ``2``: Invalid CLI arguments or missing/invalid input path.
    """
    out_console = console or Console()
    error_console = err_console or Console(stderr=True)

    if input_file is not None and input_folder is not None:
        error_console.print("[bold red]Error:[/bold red] Specify either a single FILE or -i/--input-folder, not both.")
        return 2

    if input_file is None and input_folder is None:
        error_console.print(
            "[bold red]Error:[/bold red] Provide a DICOM file path or -i/--input-folder. "
            "Run 'gosmart-dck --help' for usage."
        )
        return 2

    if input_file is not None:
        resolved_target = input_file.expanduser().resolve()
        if not resolved_target.exists():
            error_console.print(f"[bold red]Error:[/bold red] Input file does not exist: {input_file}")
            return 2
        if resolved_target.is_dir():
            error_console.print(
                f"[bold red]Error:[/bold red] '{input_file}' is a directory. Use -i / --input-folder to scan folders."
            )
            return 2
        is_folder_mode = False
    else:
        assert input_folder is not None
        resolved_target = input_folder.expanduser().resolve()
        if not resolved_target.exists():
            error_console.print(f"[bold red]Error:[/bold red] Input folder does not exist: {input_folder}")
            return 2
        if not resolved_target.is_dir():
            error_console.print(
                f"[bold red]Error:[/bold red] '{input_folder}' is a directory-only flag. "
                "Pass a single file directly without -i/--input-folder."
            )
            return 2
        is_folder_mode = True

    output_dir = (output_folder if output_folder is not None else Path.cwd()).expanduser().resolve()
    if output_dir.exists() and not output_dir.is_dir():
        error_console.print(f"[bold red]Error:[/bold red] Output path exists and is not a directory: {output_dir}")
        return 2

    _quiet_cli_loggers(verbose=verbose)

    cfg = settings or get_settings()
    cfg_updates: dict[str, object] = {}
    if dictionary_url is not None:
        cfg_updates["DICTIONARY_BASE_URL"] = dictionary_url.strip()
    if patient_name_policy is not None:
        cfg_updates["PATIENT_NAME_POLICY"] = patient_name_policy
    if cfg_updates:
        cfg = cfg.model_copy(update=cfg_updates)

    effective_redact_phi = cfg.REDACT_PHI if redact_phi is None else redact_phi
    options = ValidationOptions(
        redact_phi=effective_redact_phi,
        write_csv_reports=False,
        evaluate_pixels=evaluate_pixels,
        recursive=recursive,
        patient_name_policy=cfg.PATIENT_NAME_POLICY,
    )

    active_validator = validator or ComplianceValidator(settings=cfg)
    active_writer = report_writer or CsvReportWriterService(settings=cfg)

    started = time.perf_counter()
    results: tuple[FileValidationResult, ...]
    run_id: str
    dictionary_version: str
    run_warnings: tuple[str, ...]

    try:
        if is_folder_mode:
            batch_result = active_validator.validate_batch(resolved_target, options=options)
            if batch_result.instances_evaluated == 0:
                render_empty_folder_notice(out_console, input_folder=resolved_target, output_dir=output_dir)
                return 0
            results = batch_result.file_results
            run_id = batch_result.run_id
            dictionary_version = batch_result.dictionary_version
            run_warnings = batch_result.warnings
        else:
            single_result = active_validator.validate_file(resolved_target, options=options)
            results = (single_result,)
            run_id = single_result.run_id
            dictionary_version = single_result.dictionary_version
            run_warnings = single_result.warnings
    except DictionaryServiceError as exc:
        error_console.print(
            format_dictionary_unavailable_diagnostic(
                str(exc),
                dictionary_url=cfg.DICTIONARY_BASE_URL,
            ),
            markup=False,
        )
        return 1

    used_stems: set[str] = set()
    written_paths: list[InstanceCsvPaths] = []
    for item in results:
        status = classify_file_status(item)
        paths = active_writer.write_instance_reports(
            item,
            output_dir=output_dir,
            status=status,
            used_stems=used_stems,
        )
        written_paths.append(paths)

    diagnostics = extract_diagnostics(results, written_paths)
    requested_log_path = diagnostic_log if diagnostic_log is not None else output_dir / "gosmart_dck_diagnostics.log"
    written_log_path = write_diagnostic_log_file(
        requested_log_path,
        run_id=run_id,
        input_target=resolved_target,
        dictionary_version=dictionary_version,
        patient_name_policy=cfg.PATIENT_NAME_POLICY.value,
        diagnostics=diagnostics,
    )

    elapsed_sec = time.perf_counter() - started
    render_diagnosis_summary(
        out_console,
        run_id=run_id,
        input_target=resolved_target,
        output_dir=output_dir,
        results=results,
        written_paths=written_paths,
        elapsed_sec=elapsed_sec,
        dictionary_version=dictionary_version,
        phi_redacted=effective_redact_phi,
        warnings=run_warnings,
        verbose=verbose,
        patient_name_policy=cfg.PATIENT_NAME_POLICY.value,
        diagnostic_log_path=written_log_path,
        diagnostics=diagnostics,
    )

    has_errors = any(item.status == InstanceStatus.ERROR for item in written_paths)
    return 1 if has_errors else 0


@app.command()
def run(
    input_file: Annotated[
        Path | None,
        typer.Argument(
            help=(
                "Path to a single DICOM file to validate "
                "(saves CSV results into the current working directory unless -o/--output-folder is specified)."
            ),
        ),
    ] = None,
    input_folder: Annotated[
        Path | None,
        typer.Option(
            "-i",
            "--input-folder",
            help="Folder to scan for files to validate (skips hidden .* files and directories).",
        ),
    ] = None,
    output_folder: Annotated[
        Path | None,
        typer.Option(
            "-o",
            "--output-folder",
            help=(
                "Directory to save {sop_uid}.{status}.{iod,element,pixel}.csv reports "
                "(defaults to current working directory)."
            ),
        ),
    ] = None,
    diagnostic_log: Annotated[
        Path | None,
        typer.Option(
            "--diagnostic-log",
            help=(
                "Optional path to write the plain-text compiler diagnostic log "
                "(defaults to <output-folder>/gosmart_dck_diagnostics.log)."
            ),
        ),
    ] = None,
    recursive: Annotated[
        bool,
        typer.Option(
            "--recursive/--no-recursive",
            help="Recursively scan subdirectories when using -i/--input-folder.",
        ),
    ] = True,
    redact_phi: Annotated[
        bool | None,
        typer.Option(
            "--redact-phi/--no-redact-phi",
            help="Redact PS3.15 PHI values in element CSV output (defaults to GOSMART_DCK_REDACT_PHI).",
        ),
    ] = None,
    evaluate_pixels: Annotated[
        bool,
        typer.Option(
            "--evaluate-pixels/--no-evaluate-pixels",
            help="Run Stage 4 pixel decoding and ImageQualityGate inspection.",
        ),
    ] = True,
    dictionary_url: Annotated[
        str | None,
        typer.Option(
            "--dictionary-url",
            help="Override GoSmart Dictionary Service base URL (defaults to GOSMART_DCK_DICTIONARY_BASE_URL).",
        ),
    ] = None,
    patient_name_policy: Annotated[
        PatientNamePolicy | None,
        typer.Option(
            "--patient-name-policy",
            case_sensitive=False,
            help=(
                "Override PatientName (0010,0010) validation policy: 'standard' (PS3.5 syntax only) "
                "or 'strict' (requires Family^Given, Ideographic, and Phonetic groups; "
                "defaults to GOSMART_DCK_PATIENT_NAME_POLICY)."
            ),
        ),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option(
            "-v",
            "--verbose",
            help="Show expanded per-file diagnostic findings in console output.",
        ),
    ] = False,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show gosmart-dck version and exit.",
        ),
    ] = False,
) -> None:
    """Validate a single DICOM file or scan an input folder and write compliance CSV reports."""
    del version
    exit_code = execute_cli_validation(
        input_file=input_file,
        input_folder=input_folder,
        output_folder=output_folder,
        diagnostic_log=diagnostic_log,
        recursive=recursive,
        redact_phi=redact_phi,
        evaluate_pixels=evaluate_pixels,
        dictionary_url=dictionary_url,
        patient_name_policy=patient_name_policy,
        verbose=verbose,
    )
    if exit_code != 0:
        raise typer.Exit(code=exit_code)


def main() -> None:
    """Console script entrypoint for ``gosmart-dck`` and ``python -m gosmart_dck``."""
    app()
