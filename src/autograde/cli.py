"""Command-line interface for autograde"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import click

try:
    import tomllib
except ImportError:
    tomllib = None  # type: ignore[assignment]

from .core import AuditTrail
from .runners import (
    build_report,
    diff_submissions,
    generate_feedback_from_marking,
    normalise_submissions,
    prepare_marking_inputs,
    rename_submissions,
    score_marking_inputs_locally,
    validate_submissions,
    validate_submissions_from_data,
)


def _configure_logging(verbose: bool) -> None:
    """Configure logging verbosity for CLI execution."""
    level = logging.INFO if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )


def _load_config(config_path: Path) -> dict:
    """Load config and rebase all file/dir paths to be relative to config file location."""
    suffix = config_path.suffix.lower()
    if suffix == ".json":
        with open(config_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    elif suffix == ".toml":
        if tomllib is None:
            raise RuntimeError(
                "TOML config requires Python 3.11+ or the tomli package."
            )
        with open(config_path, "rb") as fh:
            cfg = tomllib.load(fh)
    else:
        raise ValueError("Unsupported config format. Use .toml or .json")

    def _rebase(val):
        if isinstance(val, str) and val and not Path(val).is_absolute():
            return str((config_path.parent / val).resolve())
        return val

    # Patch all known path fields in config
    for section, keys in [
        ("sources", ["code", "reports", "starter"]),
        ("run", ["output", "validate_config"]),
        ("validate", ["config"]),
        ("diff", ["starter"]),
        ("report", ["output"]),
        ("mark", ["briefing", "rubric", "output"]),
    ]:
        if section in cfg:
            for key in keys:
                if key in cfg[section]:
                    cfg[section][key] = _rebase(cfg[section][key])
    # Top-level fallbacks
    for key in ["code", "reports", "starter", "output", "validate_config", "config"]:
        if key in cfg:
            cfg[key] = _rebase(cfg[key])
    return cfg


def _cfg_value(cfg: dict, section: str, key: str):
    section_data = cfg.get(section)
    if isinstance(section_data, dict) and key in section_data:
        return section_data[key]
    return cfg.get(key)


@click.group()
@click.version_option()
def cli():
    """
    autograde: Tools for processing Blackboard submissions and automated grading.

    Keep all student data local for security and privacy.
    """
    pass


@cli.command(short_help="Organize bulk Blackboard submissions and match reports")
@click.argument(
    "code_arg",
    required=False,
    type=click.Path(exists=True, path_type=Path),
)
@click.option(
    "-c",
    "--code",
    "code_opt",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to Blackboard bulk code submission ZIP",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory (default: {zip_stem}_renamed in same location)",
)
@click.option(
    "-r",
    "--reports",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Directory or ZIP file containing student reports (PDFs)",
)
@click.option(
    "--no-cleanup",
    is_flag=True,
    help="Keep temporary extraction directory",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Process only the first N submissions (quick mode)",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def rename(code_arg, code_opt, output, reports, no_cleanup, limit, verbose):
    """
    Organize bulk Blackboard submissions by student name.

    This command:
    1. Extracts the bulk submission ZIP
    2. Parses student metadata from .txt files
    3. Organizes code by student name
    4. (Optional) Matches and copies student reports

    Output structure:
    \b
        output_dir/
        ├── FirstName_LastName_(ID)/
        │   ├── code/
        │   │   └── [extracted code files]
        │   ├── report/
        │   │   └── [matching report PDF]
        │   ├── FirstName_LastName_(ID).txt
        │   └── errors.txt (if any errors)

    Example:
    \b
        autograde rename -c submissions.zip -r reports_dir/ -v
        autograde rename submissions.zip -r reports_dir/ -v
    """
    code_zip = code_opt or code_arg
    if code_zip is None:
        raise click.UsageError(
            "Missing code zip. Provide either --code/-c or CODE_ARG."
        )

    _configure_logging(verbose)

    try:
        output_path = rename_submissions(
            str(code_zip),
            reports_dir=str(reports) if reports else None,
            output_dir=str(output) if output else None,
            cleanup=not no_cleanup,
            verbose=verbose,
            limit=limit,
        )
        click.echo(
            click.style(
                f"✓ Success! Organized submissions in: {output_path}", fg="green"
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(
            click.style(f"✗ Error processing submissions: {e}", fg="red"), err=True
        )
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Normalise nested submission directory structures")
@click.argument(
    "input_arg",
    required=False,
    type=click.Path(exists=True, path_type=Path),
)
@click.option(
    "-i",
    "--input",
    "input_opt",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to renamed submissions directory (e.g. data/code_renamed)",
)
@click.option(
    "-s",
    "--starter",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional starter code zip used to match expected project root",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Analyse and report changes without modifying files",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Process only the first N student directories (quick mode)",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def normalise(input_arg, input_opt, starter, dry_run, limit, verbose):
    """
    Normalise student code directory roots for consistency.

    This command:
    1. Removes common archive noise (__MACOSX, .DS_Store)
    2. Flattens wrapper directories under each student's code directory
    3. Uses starter code structure (if supplied) to pick the best project root
    4. Writes a summary JSON report in the submissions directory

    Example:
    \b
        autograde normalise -i data/code_renamed -s data/CMP1140-LeaderboardStarter-master.zip
        autograde normalise --input data/code_renamed --dry-run
    """
    submissions_dir = input_opt or input_arg
    if submissions_dir is None:
        raise click.UsageError(
            "Missing submissions directory. Provide either --input/-i or INPUT_ARG."
        )

    _configure_logging(verbose)

    try:
        summary = normalise_submissions(
            submissions_dir=str(submissions_dir),
            starter_zip=str(starter) if starter else None,
            dry_run=dry_run,
            limit=limit,
        )
        summary_file = (
            Path(summary.submissions_dir) / "normalise_summary.dryrun.json"
            if summary.dry_run
            else Path(summary.submissions_dir) / "normalise_summary.json"
        )
        click.echo(
            click.style(
                (
                    "✓ Success! Normalised "
                    f"{summary.total_students} submissions "
                    f"(flattened: {summary.flattened_students}, "
                    f"unchanged: {summary.unchanged_students}, "
                    f"errors: {summary.errored_students}).\n"
                    f"Summary: {summary_file}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(
            click.style(f"✗ Error normalising submissions: {e}", fg="red"), err=True
        )
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Run rename + normalise pipeline with audit trail")
@click.option(
    "-c",
    "--code",
    type=click.Path(exists=True, path_type=Path),
    required=False,
    help="Path to Blackboard bulk code submission ZIP",
)
@click.option(
    "-C",
    "--config",
    "run_config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Path to run config file (.toml/.json) with sources and pipeline options",
)
@click.option(
    "-r",
    "--reports",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional reports directory or ZIP file",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for renamed submissions",
)
@click.option(
    "-s",
    "--starter",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional starter code zip for structural matching during normalise",
)
@click.option(
    "--force",
    is_flag=True,
    help="Reprocess all submissions instead of only new additions",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Run normalisation in dry-run mode",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Process only the first N submissions across pipeline stages",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
@click.option(
    "--diff-report",
    is_flag=True,
    help="Generate per-student code diff reports against starter code",
)
@click.option(
    "--diff-include-glob",
    multiple=True,
    help="Glob pattern for files included in diff reports (repeatable)",
)
@click.option(
    "--diff-pdf",
    is_flag=True,
    help="Also generate submission_report.pdf for each student",
)
@click.option(
    "--validate-config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help=(
        "Optional validate config file; if omitted, run can use inline "
        "steps from --config"
    ),
)
@click.option(
    "--report",
    "build_cohort_report",
    is_flag=True,
    help="Build a cohort CSV report after the pipeline completes",
)
def run(
    code,
    run_config,
    reports,
    output,
    starter,
    force,
    dry_run,
    limit,
    verbose,
    diff_report,
    diff_include_glob,
    diff_pdf,
    validate_config,
    build_cohort_report,
):
    """
    Run the preprocessing pipeline with an audit trail.

    Default behavior:
    - Existing submissions in output are skipped during rename.
    - Only newly added submissions are normalised.

    Use --force to reprocess all submissions.
    """
    _configure_logging(verbose)

    cfg = _load_config(run_config) if run_config else {}

    code = code or _cfg_value(cfg, "sources", "code")
    reports = reports or _cfg_value(cfg, "sources", "reports")
    starter = starter or _cfg_value(cfg, "sources", "starter")
    output = output or _cfg_value(cfg, "run", "output")
    normalise_expected_root_entries = _cfg_value(
        cfg, "normalise", "expected_root_entries"
    )
    normalise_required_root_patterns = _cfg_value(
        cfg, "normalise", "required_root_patterns"
    )
    limit = limit if limit is not None else _cfg_value(cfg, "run", "limit")
    if limit is not None:
        limit = int(limit)
    force = force or bool(_cfg_value(cfg, "run", "force"))
    dry_run = dry_run or bool(_cfg_value(cfg, "run", "dry_run"))
    diff_report = diff_report or bool(_cfg_value(cfg, "diff", "enabled"))
    build_cohort_report = build_cohort_report or bool(
        _cfg_value(cfg, "report", "enabled")
    )
    diff_pdf = diff_pdf or bool(_cfg_value(cfg, "diff", "pdf"))
    diff_include_globs_cfg = _cfg_value(cfg, "diff", "include_globs")
    diff_include_globs = (
        list(diff_include_glob)
        if diff_include_glob
        else (list(diff_include_globs_cfg) if diff_include_globs_cfg else None)
    )
    validate_config = (
        validate_config
        or _cfg_value(cfg, "validate", "config")
        or _cfg_value(cfg, "run", "validate_config")
    )
    inline_steps = cfg.get("steps")
    inline_validate_steps = _cfg_value(cfg, "validate", "steps")
    inline_validate_working_dir = _cfg_value(cfg, "validate", "working_dir")

    inline_validate_config_data = None
    if validate_config is None:
        candidate_steps = inline_validate_steps or inline_steps
        if candidate_steps is not None:
            inline_validate_config_data = {"steps": candidate_steps}
            if inline_validate_working_dir is not None:
                inline_validate_config_data["working_dir"] = inline_validate_working_dir

    if code is None:
        raise click.UsageError(
            "Missing code zip. Provide --code or set sources.code in --config."
        )

    code = Path(code)
    if reports is not None:
        reports = Path(reports)
    if starter is not None:
        starter = Path(starter)
    if diff_report and starter is None:
        raise click.UsageError(
            "Diff reporting requires starter code. Provide --starter or sources.starter in --config."
        )
    if validate_config is not None:
        validate_config = Path(validate_config)

    output_dir = output or (code.parent / f"{code.stem}_renamed")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    audit = AuditTrail(output_dir)
    audit.start(
        command="run",
        parameters={
            "code": str(code),
            "reports": str(reports) if reports else None,
            "output": str(output_dir),
            "starter": str(starter) if starter else None,
            "force": force,
            "dry_run": dry_run,
            "limit": limit,
            "run_config": str(run_config) if run_config else None,
            "validate_config": str(validate_config) if validate_config else None,
            "inline_validate_steps": bool(inline_validate_config_data),
            "normalise_expected_root_entries": normalise_expected_root_entries,
            "normalise_required_root_patterns": normalise_required_root_patterns,
            "diff_report": diff_report,
            "diff_include_globs": diff_include_globs,
        },
    )

    try:
        rename_started = datetime.now(timezone.utc).isoformat()
        rename_summary = rename_submissions(
            submission_zip=str(code),
            reports_dir=str(reports) if reports else None,
            output_dir=str(output_dir),
            cleanup=True,
            verbose=verbose,
            skip_existing=not force,
            limit=limit,
            return_summary=True,
        )
        rename_finished = datetime.now(timezone.utc).isoformat()

        audit.add_step(
            name="rename",
            status="success",
            started_at=rename_started,
            finished_at=rename_finished,
            details={
                "total_submissions": rename_summary.total_submissions,
                "unique_students": rename_summary.unique_students,
                "processed_submissions": rename_summary.processed_submissions,
                "skipped_existing": rename_summary.skipped_existing,
                "superseded_attempts": rename_summary.superseded_attempts,
                "errored_submissions": rename_summary.errored_submissions,
                "report_matches": rename_summary.report_matches,
                "summary_file": str(
                    Path(rename_summary.output_dir) / "rename_summary.json"
                ),
            },
        )

        target_students = {
            result.student
            for result in rename_summary.results
            if result.status.startswith("processed")
        }

        normalise_started = datetime.now(timezone.utc).isoformat()
        normalise_summary = normalise_submissions(
            submissions_dir=str(output_dir),
            starter_zip=str(starter) if starter else None,
            dry_run=dry_run,
            only_students=target_students,
            limit=limit,
            expected_root_entries=(
                set(normalise_expected_root_entries)
                if normalise_expected_root_entries
                else None
            ),
            required_root_patterns=(
                list(normalise_required_root_patterns)
                if normalise_required_root_patterns
                else None
            ),
        )
        normalise_finished = datetime.now(timezone.utc).isoformat()

        audit.add_step(
            name="normalise",
            status="success",
            started_at=normalise_started,
            finished_at=normalise_finished,
            details={
                "total_students": normalise_summary.total_students,
                "flattened_students": normalise_summary.flattened_students,
                "unchanged_students": normalise_summary.unchanged_students,
                "errored_students": normalise_summary.errored_students,
                "dry_run": normalise_summary.dry_run,
                "summary_file": str(
                    Path(normalise_summary.submissions_dir)
                    / (
                        "normalise_summary.dryrun.json"
                        if normalise_summary.dry_run
                        else "normalise_summary.json"
                    )
                ),
            },
        )

        validate_summary = None
        if validate_config is not None or inline_validate_config_data is not None:
            validate_started = datetime.now(timezone.utc).isoformat()
            if validate_config is not None:
                validate_summary = validate_submissions(
                    submissions_dir=str(output_dir),
                    config_file=str(validate_config),
                    force=force,
                    only_students=target_students,
                    limit=limit,
                )
            else:
                validate_summary = validate_submissions_from_data(
                    submissions_dir=str(output_dir),
                    config_data=inline_validate_config_data,
                    config_label=str(run_config) if run_config else "<inline-config>",
                    force=force,
                    only_students=target_students,
                    limit=limit,
                )
            validate_finished = datetime.now(timezone.utc).isoformat()

            audit.add_step(
                name="validate",
                status="success",
                started_at=validate_started,
                finished_at=validate_finished,
                details={
                    "total_students": validate_summary.total_students,
                    "passed_students": validate_summary.passed_students,
                    "failed_students": validate_summary.failed_students,
                    "errored_students": validate_summary.errored_students,
                    "skipped_students": validate_summary.skipped_students,
                    "summary_file": str(
                        Path(validate_summary.submissions_dir) / "validate_summary.json"
                    ),
                },
            )

        diff_summary = None
        if diff_report:
            diff_started = datetime.now(timezone.utc).isoformat()
            diff_summary = diff_submissions(
                submissions_dir=str(output_dir),
                starter_zip=str(starter),
                only_students=target_students,
                limit=limit,
                include_globs=diff_include_globs,
                pdf=diff_pdf,
            )
            diff_finished = datetime.now(timezone.utc).isoformat()

            audit.add_step(
                name="diff",
                status="success",
                started_at=diff_started,
                finished_at=diff_finished,
                details={
                    "total_students": diff_summary.total_students,
                    "processed_students": diff_summary.processed_students,
                    "errored_students": diff_summary.errored_students,
                    "summary_file": str(
                        Path(diff_summary.submissions_dir) / "code_diff_summary.json"
                    ),
                },
            )

        report_summary = None
        if build_cohort_report:
            report_summary = build_report(submissions_dir=output_dir)
            audit.add_step(
                name="report",
                status="success",
                started_at=datetime.now(timezone.utc).isoformat(),
                finished_at=datetime.now(timezone.utc).isoformat(),
                details={
                    "total_students": report_summary.total_students,
                    "output_file": report_summary.output_file,
                    "step_names": report_summary.step_names,
                },
            )

        audit_file = audit.finish(status="success")
        validate_msg = ""
        if validate_summary is not None:
            validate_msg = (
                f" Validate passed: {validate_summary.passed_students}/"
                f"{validate_summary.total_students}."
            )
        diff_msg = ""
        if diff_summary is not None:
            diff_msg = f" Diff reports: {diff_summary.processed_students}."
        report_msg = ""
        if report_summary is not None:
            report_msg = f" Report: {report_summary.output_file}."
        click.echo(
            click.style(
                (
                    "✓ Pipeline complete. "
                    f"Rename processed: {rename_summary.processed_submissions}, "
                    f"skipped: {rename_summary.skipped_existing}, "
                    f"older attempts discarded: {rename_summary.superseded_attempts}. "
                    f"Normalise flattened: {normalise_summary.flattened_students}."
                    f"{diff_msg}"
                    f"{validate_msg}"
                    f"{report_msg}\n"
                    f"Audit: {audit_file}"
                ),
                fg="green",
            )
        )
    except Exception as e:
        audit_file = audit.finish(status="failed")
        click.echo(click.style(f"✗ Pipeline failed: {e}", fg="red"), err=True)
        click.echo(click.style(f"Audit: {audit_file}", fg="yellow"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Run validation steps against normalised submissions")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Path to normalised submissions directory",
)
@click.option(
    "-c",
    "--config",
    "config_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Path to validate config file (.toml or .json)",
)
@click.option(
    "--force",
    is_flag=True,
    help="Re-validate submissions even if results already exist",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Validate only the first N student directories (quick mode)",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def validate(submissions_dir, config_file, force, limit, verbose):
    """
    Run configurable validation steps against normalised submissions.

    Steps are defined in a TOML or JSON config file. Two step types are
    supported:

    \b
      command  — run a shell command; passes if exit code is 0
      diff     — run a command and compare stdout to an expected output file

    Results are written per-student to validate_results.json and a
    validate_summary.json is created in the submissions directory.

    Example config (validate.toml):

    \b
        [[steps]]
        name = "build"
        type = "command"
        run = "dotnet build"
        timeout = 120

        [[steps]]
        name = "test"
        type = "command"
        run = "dotnet test --project Leaderboard.App"

        [[steps]]
        name = "expected output"
        type = "diff"
        run = "dotnet run --project Leaderboard.App"
        expected = "expected_output.txt"

    Example usage:

    \b
        autograde validate -i data/code_renamed -c validate.toml
        autograde validate -i data/code_renamed -c validate.toml --force
        autograde validate -i data/code_renamed -c validate.toml --limit 5
    """
    _configure_logging(verbose)

    try:
        summary = validate_submissions(
            submissions_dir=str(submissions_dir),
            config_file=str(config_file),
            force=force,
            limit=limit,
        )
        summary_file = Path(summary.submissions_dir) / "validate_summary.json"
        click.echo(
            click.style(
                (
                    f"✓ Validation complete. "
                    f"{summary.passed_students}/{summary.total_students} passed, "
                    f"{summary.failed_students} failed, "
                    f"{summary.errored_students} errored, "
                    f"{summary.skipped_students} skipped.\n"
                    f"Summary: {summary_file}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Validation failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Generate code diff reports against starter code")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Path to normalised submissions directory",
)
@click.option(
    "-s",
    "--starter",
    "starter_zip",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Path to starter code zip",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Diff only the first N student directories",
)
@click.option(
    "--include-glob",
    multiple=True,
    help="Glob pattern for files to diff (repeatable), e.g. *.cs",
)
@click.option(
    "--pdf",
    is_flag=True,
    help="Also generate submission_report.pdf for each student",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def diff(submissions_dir, starter_zip, limit, include_glob, pdf, verbose):
    """
    Generate per-student code diffs against starter code.

    For each student:
    - compares text source files in code/ against starter zip contents
    - writes a submission_report.md report with pipeline summary and diff snippets

    Also writes code_diff_summary.json at the submissions root.
    """
    _configure_logging(verbose)

    try:
        summary = diff_submissions(
            submissions_dir=str(submissions_dir),
            starter_zip=str(starter_zip),
            limit=limit,
            include_globs=list(include_glob) if include_glob else None,
            pdf=pdf,
        )
        summary_file = Path(summary.submissions_dir) / "code_diff_summary.json"
        click.echo(
            click.style(
                (
                    "✓ Diff complete. "
                    f"Processed: {summary.processed_students}, "
                    f"errors: {summary.errored_students}.\n"
                    f"Summary: {summary_file}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Diff failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Build cohort CSV report from pipeline results")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Path to submissions directory (output of rename/normalise/validate)",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output CSV path (default: <submissions_dir>/cohort_report.csv)",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def report(submissions_dir, output, verbose):
    """
    Aggregate per-student pipeline results into a cohort CSV.

    Reads (where present) from the submissions directory:
    - normalise_summary.json  — per-student normalise status
    - code_diff_summary.json  — per-student diff file counts
    - <student>/validate_results.json — per-step pass/fail

    Produces one row per student with columns:
    student, normalise_status, validate_status, step:<name>...,
    steps_passed, steps_failed, and diff_* columns if diff data is present.

    Example:
    \b
        autograde report -i data/code_renamed
        autograde report -i data/code_renamed -o results/cohort.csv
    """
    _configure_logging(verbose)

    try:
        summary = build_report(
            submissions_dir=submissions_dir,
            output_file=output,
        )
        step_detail = (
            f", steps: {', '.join(summary.step_names)}" if summary.step_names else ""
        )
        click.echo(
            click.style(
                f"✓ Report written: {summary.output_file} "
                f"({summary.total_students} students{step_detail})",
                fg="green",
            )
        )
    except Exception as e:
        click.echo(click.style(f"✗ Report failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


@cli.command(short_help="Prepare structured LLM marking inputs from rubric and evidence")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Path to submissions directory containing per-student reports/results",
)
@click.option(
    "-C",
    "--config",
    "mark_config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional config file; reads [mark] briefing/rubric/output and [run] output",
)
@click.option(
    "--briefing",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Assessment briefing document (.pdf/.txt/.md)",
)
@click.option(
    "--rubric",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Marking rubric / CRG document (.pdf/.txt/.md)",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for marking prep files (default: <submissions>/.autograde/marking)",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Prepare marking inputs only for the first N student directories",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def mark(submissions_dir, mark_config, briefing, rubric, output, limit, verbose):
    """
    Prepare structured marking inputs for a separate LLM-assisted marking workflow.

    This command is intentionally separate from `autograde run`.
    It does not execute any model calls. Instead it:
    - extracts/normalises briefing and rubric materials
    - builds one structured evidence pack per student
    - writes prompt-ready JSON files for downstream LLM scoring
    """
    _configure_logging(verbose)

    cfg = _load_config(mark_config) if mark_config else {}
    submissions_dir = submissions_dir or _cfg_value(cfg, "run", "output")
    briefing = briefing or _cfg_value(cfg, "mark", "briefing")
    rubric = rubric or _cfg_value(cfg, "mark", "rubric")
    output = output or _cfg_value(cfg, "mark", "output")
    limit = limit if limit is not None else _cfg_value(cfg, "mark", "limit")
    if limit is not None:
        limit = int(limit)

    if submissions_dir is None:
        raise click.UsageError(
            "Missing submissions directory. Provide --input or set run.output in --config."
        )
    if briefing is None:
        raise click.UsageError(
            "Missing briefing file. Provide --briefing or set mark.briefing in --config."
        )
    if rubric is None:
        raise click.UsageError(
            "Missing rubric file. Provide --rubric or set mark.rubric in --config."
        )

    try:
        summary = prepare_marking_inputs(
            submissions_dir=str(submissions_dir),
            briefing_file=str(briefing),
            rubric_file=str(rubric),
            output_dir=str(output) if output else None,
            limit=limit,
        )
        click.echo(
            click.style(
                (
                    "✓ Marking inputs prepared. "
                    f"Students: {summary.total_students}. "
                    f"Materials: {summary.materials_file}.\n"
                    f"Output: {summary.output_dir}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)


@cli.command(short_help="Score prepared marking inputs locally using Ollama")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Path to submissions directory containing marking prompt files",
)
@click.option(
    "-C",
    "--config",
    "mark_config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional config file; reads [mark] model and [run] output",
)
@click.option(
    "-m",
    "--model",
    type=str,
    default=None,
    help="Local Ollama model name, e.g. llama3.1:8b",
)
@click.option(
    "--force",
    is_flag=True,
    help="Re-score students even if llm_marking.json already exists",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Score only the first N student directories",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def score_local(submissions_dir, mark_config, model, force, limit, verbose):
    """
    Run local LLM scoring with Ollama against prompt files prepared by `autograde mark`.
    """
    _configure_logging(verbose)

    cfg = _load_config(mark_config) if mark_config else {}
    submissions_dir = submissions_dir or _cfg_value(cfg, "run", "output")
    model = model or _cfg_value(cfg, "mark", "model")
    limit = limit if limit is not None else _cfg_value(cfg, "mark", "limit")
    if limit is not None:
        limit = int(limit)

    if submissions_dir is None:
        raise click.UsageError(
            "Missing submissions directory. Provide --input or set run.output in --config."
        )
    if model is None:
        raise click.UsageError(
            "Missing local model name. Provide --model or set mark.model in --config."
        )

    try:
        summary = score_marking_inputs_locally(
            submissions_dir=str(submissions_dir),
            model=str(model),
            limit=limit,
            force=force,
        )
        click.echo(
            click.style(
                (
                    "✓ Local scoring complete. "
                    f"Scored: {summary.scored_students}/{summary.total_students}, "
                    f"errors: {summary.errored_students}.\n"
                    f"Summary: {summary.summary_file}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)


@cli.command(short_help="Generate consistent feedback from llm_marking.json files")
@click.option(
    "-i",
    "--input",
    "submissions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Path to submissions directory containing marking outputs",
)
@click.option(
    "-C",
    "--config",
    "mark_config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional config file; reads [run] output",
)
@click.option(
    "--force",
    is_flag=True,
    help="Regenerate feedback even if feedback.md already exists",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="Generate feedback only for the first N student directories",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def feedback(submissions_dir, mark_config, force, limit, verbose):
    """
    Deterministically render per-student feedback from structured LLM marking output.
    """
    _configure_logging(verbose)

    cfg = _load_config(mark_config) if mark_config else {}
    submissions_dir = submissions_dir or _cfg_value(cfg, "run", "output")
    limit = limit if limit is not None else _cfg_value(cfg, "mark", "limit")
    if limit is not None:
        limit = int(limit)

    if submissions_dir is None:
        raise click.UsageError(
            "Missing submissions directory. Provide --input or set run.output in --config."
        )

    try:
        summary = generate_feedback_from_marking(
            submissions_dir=str(submissions_dir),
            limit=limit,
            force=force,
        )
        click.echo(
            click.style(
                (
                    "✓ Feedback generation complete. "
                    f"Generated: {summary.generated_students}/{summary.total_students}, "
                    f"errors: {summary.errored_students}.\n"
                    f"Summary: {summary.summary_file}"
                ),
                fg="green",
            )
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Feedback generation failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Local scoring failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Marking prep failed: {e}", fg="red"), err=True)
        if verbose:
            import traceback

            traceback.print_exc()
        raise click.exceptions.Exit(1)


if __name__ == "__main__":
    cli()
