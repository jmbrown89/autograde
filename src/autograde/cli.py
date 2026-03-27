"""Command-line interface for autograde"""

import click
import logging
from pathlib import Path

from .runners.rename import rename_submissions

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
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
    "submission_zip",
    type=click.Path(exists=True, path_type=Path),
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
def rename(submission_zip, output, reports, no_cleanup, verbose):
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
        autograde rename submissions.zip -r reports_dir/ -v
    """
    try:
        output_path = rename_submissions(
            str(submission_zip),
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


if __name__ == "__main__":
    cli()
