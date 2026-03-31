"""Runner modules for different workflows"""

from .diff import diff_submissions
from .mark import (
    generate_feedback_from_marking,
    prepare_marking_inputs,
    score_marking_inputs_locally,
)
from .normalise import normalise_submissions
from .rename import rename_submissions
from .report import build_report
from .validate import validate_submissions, validate_submissions_from_data

__all__ = [
    "build_report",
    "diff_submissions",
    "prepare_marking_inputs",
    "score_marking_inputs_locally",
    "generate_feedback_from_marking",
    "rename_submissions",
    "normalise_submissions",
    "validate_submissions",
    "validate_submissions_from_data",
]
