"""Core modules for submission processing and matching"""

from .submission import SubmissionMetadata, parse_blackboard_txt
from .matcher import NameMatcher

__all__ = ["SubmissionMetadata", "parse_blackboard_txt", "NameMatcher"]
