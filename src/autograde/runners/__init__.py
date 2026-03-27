"""Runner modules for different workflows"""

from .normalise import normalise_submissions
from .rename import rename_submissions

__all__ = ["rename_submissions", "normalise_submissions"]
