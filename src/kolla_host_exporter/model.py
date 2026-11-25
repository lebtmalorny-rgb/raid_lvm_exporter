"""Collector results do not expose implementation exceptions or commands."""

from dataclasses import dataclass, field
from typing import Any, Dict


class Unsupported(Exception):
    """This host does not provide a compatible data source."""


@dataclass
class Result:
    data: Dict[str, Any]
    partial: bool = False
    skipped: int = 0
    supported: bool = True
    state: Dict[str, Any] = field(default_factory=dict)
    # Some sources can authoritatively report that prior observations are invalid.
    replace_on_partial: bool = False
