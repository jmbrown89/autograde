"""Compatibility shim for legacy invocation.

Prefer using the package CLI:
    autograde rename <submission-zip> [-r reports-dir-or-zip] [-o output-dir]
"""

from pathlib import Path
import argparse
import warnings

from autograde.runners.rename import rename_submissions


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Legacy wrapper for autograde rename workflow"
    )
    parser.add_argument("submission_zip", help="Path to Blackboard bulk code zip")
    parser.add_argument(
        "reports",
        nargs="?",
        default=None,
        help="Optional reports directory or reports zip",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Optional output directory",
    )
    parser.add_argument(
        "--no-cleanup",
        action="store_true",
        help="Keep temporary extraction directories",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose logging",
    )

    args = parser.parse_args()

    warnings.warn(
        "`python rename/rename.py ...` is deprecated. Use `autograde rename ...` instead.",
        DeprecationWarning,
        stacklevel=2,
    )

    output_path = rename_submissions(
        submission_zip=str(Path(args.submission_zip)),
        reports_dir=str(Path(args.reports)) if args.reports else None,
        output_dir=str(Path(args.output)) if args.output else None,
        cleanup=not args.no_cleanup,
        verbose=args.verbose,
    )
    print(output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
