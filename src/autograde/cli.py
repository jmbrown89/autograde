"""Command-line interface for autograde"""

import click
import logging
from pathlib import Path

from .runners import normalise_submissions, rename_submissions


def _configure_logging(verbose: bool) -> None:
    """Configure logging verbosity for CLI execution."""
    level = logging.INFO if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )


@click.group()
@click.version_option()
def cli():
    """
    autograde: Tools for processing Blackboard submissions and automated grading.

    Keep all student data local for security and privacy.
    """
    pass


@cli.command(
    short_help="Organize bulk Blackboard submissions and match reports"
)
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
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def rename(code_arg, code_opt, output, reports, no_cleanup, verbose):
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
        )
        click.echo(
            click.style(f"✓ Success! Organized submissions in: {output_path}", fg="green")
        )
    except FileNotFoundError as e:
        click.echo(click.style(f"✗ Error: {e}", fg="red"), err=True)
        raise click.Exit(1)
    except Exception as e:
        click.echo(
            click.style(f"✗ Error processing submissions: {e}", fg="red"), err=True
        )
        if verbose:
            import traceback
            traceback.print_exc()
        raise click.Exit(1)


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
    "-v",
    "--verbose",
    is_flag=True,
    help="Enable verbose logging",
)
def normalise(input_arg, input_opt, starter, dry_run, verbose):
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
        raise click.Exit(1)
    except Exception as e:
        click.echo(click.style(f"✗ Error normalising submissions: {e}", fg="red"), err=True)
        if verbose:
            import traceback
            traceback.print_exc()
        raise click.Exit(1)


if __name__ == "__main__":
    cli()
