"""Compatibility package for legacy imports.

New code should import from `autograde.runners.rename`.
"""

from .rename import main

__all__ = ["main"]
