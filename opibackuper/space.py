"""磁盘剩余空间查询、固定预算与写入期监控。"""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from .config import Config
from .models import SpaceSnapshot

ProgressCb = Optional[Callable[[str], None]]


class SpaceExhausted(RuntimeError):
    """写入过程中剩余空间跌破最小下限。"""


class SpaceMonitor:
    """空间预算在预扫描前固定，写入过程只监控剩余空间下限。"""

    def __init__(
        self,
        config: Config,
        path: Optional[Path] = None,
        progress: ProgressCb = None,
        log: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self.cfg = config
        self.path = Path(path) if path is not None else config.expanded_backup_root()
        self.progress = progress or (lambda _m: None)
        self.log = log
        self.snapshots: List[SpaceSnapshot] = []
        first = self.query()
        self.budget_bytes = int(first * max(0.0, min(1.0, config.space.budget_ratio)))
        self.min_free_bytes = config.space.min_free_bytes

    def query(self) -> int:
        target = self.path
        while not target.exists() and target.parent != target:
            target = target.parent
        if not target.exists():
            target = Path(os.path.expanduser("~"))
        return int(shutil.disk_usage(str(target)).free)

    def snapshot(
        self,
        normal_estimate: int = 0,
        degraded_estimate: int = 0,
        note: str = "",
    ) -> SpaceSnapshot:
        free = self.query()
        snap = SpaceSnapshot(
            path=str(self.path),
            free_bytes=free,
            budget_bytes=self.budget_bytes,
            min_free_bytes=self.min_free_bytes,
            normal_estimate=int(normal_estimate),
            degraded_estimate=int(degraded_estimate),
        )
        self.snapshots.append(snap)
        message = (
            f"[空间] {note or '查询'}：剩余 {free} 字节，预算 {self.budget_bytes} 字节，"
            f"正常预估 {snap.normal_estimate}，降级预估 {snap.degraded_estimate}，"
            f"正常满足={snap.normal_ok}，降级满足={snap.degraded_ok}"
        )
        self.progress(message)
        if self.log:
            record = snap.to_dict()
            record["note"] = note
            record["queried_at"] = datetime.now().isoformat(timespec="seconds")
            self.log(record)
        return snap

    def check_during_write(self, note: str = "写入监控") -> SpaceSnapshot:
        snap = self.snapshot(0, 0, note)
        if snap.free_bytes < self.min_free_bytes:
            raise SpaceExhausted(
                f"剩余空间 {snap.free_bytes} 字节低于最小下限 {self.min_free_bytes} 字节"
            )
        return snap
