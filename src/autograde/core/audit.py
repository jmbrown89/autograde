"""Audit trail utilities for end-to-end pipeline runs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AuditStep:
    name: str
    status: str
    started_at: str
    finished_at: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AuditRun:
    run_id: str
    command: str
    started_at: str
    finished_at: Optional[str] = None
    status: str = "running"
    parameters: Dict[str, Any] = field(default_factory=dict)
    steps: List[AuditStep] = field(default_factory=list)


class AuditTrail:
    """Write one JSON audit file per pipeline run."""

    def __init__(self, output_root: Path):
        self.output_root = Path(output_root)
        self.audit_dir = self.output_root / ".autograde" / "audit"
        self.audit_dir.mkdir(parents=True, exist_ok=True)

        self.run = AuditRun(
            run_id=f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid4().hex[:8]}",
            command="",
            started_at=_now_iso(),
        )

    def start(self, command: str, parameters: Dict[str, Any]) -> None:
        self.run.command = command
        self.run.parameters = parameters
        self._flush()

    def add_step(
        self,
        name: str,
        status: str,
        started_at: str,
        finished_at: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.run.steps.append(
            AuditStep(
                name=name,
                status=status,
                started_at=started_at,
                finished_at=finished_at,
                details=details or {},
            )
        )
        self._flush()

    def finish(self, status: str) -> Path:
        self.run.status = status
        self.run.finished_at = _now_iso()
        return self._flush()

    def _flush(self) -> Path:
        out_file = self.audit_dir / f"run_{self.run.run_id}.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(asdict(self.run), f, indent=2)
        latest = self.audit_dir / "latest.json"
        with open(latest, "w", encoding="utf-8") as f:
            json.dump(asdict(self.run), f, indent=2)
        return out_file
