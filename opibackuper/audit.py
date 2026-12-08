"""审计日志：JSONL 追加写入与报告导出。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional


class Audit:
    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path

    def log(self, event: Dict[str, Any]) -> None:
        record = dict(event)
        record.setdefault("timestamp", datetime.now().isoformat(timespec="seconds"))
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def export_report(self, report: Dict[str, Any], target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def read_events(self, limit: int = 200) -> list:
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        events = []
        for line in lines[-max(1, limit):]:
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events


def make_audit(config) -> Audit:
    return Audit(config.audit_log_path())
