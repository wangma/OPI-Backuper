"""打包器：把扫描结果写入 zip / tar.gz，并附带清单与还原脚本。"""

from __future__ import annotations

import json
import os
import tarfile
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from .config import Config
from .scanner import ScanItem, ScanResult, format_bytes

ProgressCb = Optional[Callable[[str], None]]
PercentCb = Optional[Callable[[float], None]]


@dataclass
class PackResult:
    archive_path: Path
    file_count: int
    total_bytes: int
    archive_bytes: int
    duration_s: float
    manifest_path: Optional[Path] = None


class Packer:
    def __init__(
        self,
        config: Config,
        progress: ProgressCb = None,
        percent: PercentCb = None,
    ) -> None:
        self.cfg = config
        self.progress = progress or (lambda _m: None)
        self.percent = percent or (lambda _p: None)

    # ------------------------------------------------------------------
    def _archive_name(self) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        host = os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "host")
        host = "".join(c for c in host if c.isalnum() or c in "-_") or "host"
        ext = "tar.gz" if self.cfg.archive_format == "tar.gz" else "zip"
        return f"{self.cfg.archive_prefix}-{host}-{stamp}.{ext}"

    def _arcname(self, item: ScanItem) -> str:
        """计算压缩包内路径。"""
        if self.cfg.keep_absolute_layout:
            # 去掉盘符/根，保留完整层级
            parts = item.path.parts
            if parts and parts[0] in ("/", "\\"):
                parts = parts[1:]
            return "/".join(parts)
        try:
            rel = item.path.relative_to(item.root)
        except ValueError:
            rel = Path(item.path.name)
        return str(rel).replace("\\", "/")

    # ------------------------------------------------------------------
    def pack(self, scan: ScanResult) -> PackResult:
        out_dir = self.cfg.expanded_output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        archive_path = out_dir / self._archive_name()

        started = time.time()
        total = len(scan.files)
        self.progress(f"输出压缩包: {archive_path}")
        self.progress(f"待打包文件: {total} 个，共 {format_bytes(scan.total_bytes)}")

        manifest = self._build_manifest(scan, archive_path)

        if self.cfg.archive_format == "tar.gz":
            self._pack_tar(archive_path, scan, manifest, total)
        else:
            self._pack_zip(archive_path, scan, manifest, total)

        duration = time.time() - started
        archive_bytes = archive_path.stat().st_size if archive_path.exists() else 0
        self.progress(
            f"完成：{archive_path.name}  {format_bytes(archive_bytes)}  "
            f"（{duration:.1f}s，压缩率 {self._ratio(scan.total_bytes, archive_bytes)}）"
        )
        self.percent(100.0)

        manifest_path = None
        if self.cfg.write_manifest:
            manifest_path = archive_path.with_suffix(archive_path.suffix + ".manifest.json")
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.progress(f"清单文件: {manifest_path}")

        return PackResult(
            archive_path=archive_path,
            file_count=total,
            total_bytes=scan.total_bytes,
            archive_bytes=archive_bytes,
            duration_s=duration,
            manifest_path=manifest_path,
        )

    # ------------------------------------------------------------------
    def _pack_zip(
        self,
        archive_path: Path,
        scan: ScanResult,
        manifest: dict,
        total: int,
    ) -> None:
        level = max(0, min(9, int(self.cfg.compression_level)))
        with zipfile.ZipFile(
            archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level
        ) as zf:
            for idx, item in enumerate(scan.files, 1):
                arc = self._arcname(item)
                try:
                    zf.write(item.path, arc)
                except (OSError, PermissionError) as exc:
                    self.progress(f"  跳过（无法读取）: {item.path} ({exc})")
                if idx % 200 == 0 or idx == total:
                    self.percent(idx / max(total, 1) * 100.0)
                    self.progress(f"  已写入 {idx}/{total}")
            if self.cfg.write_manifest:
                zf.writestr(
                    "MANIFEST.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                )
            if self.cfg.write_restore_script:
                zf.writestr("restore.sh", self._restore_script())

    def _pack_tar(
        self,
        archive_path: Path,
        scan: ScanResult,
        manifest: dict,
        total: int,
    ) -> None:
        with tarfile.open(archive_path, "w:gz") as tf:
            for idx, item in enumerate(scan.files, 1):
                arc = self._arcname(item)
                try:
                    tf.add(str(item.path), arcname=arc, recursive=False)
                except (OSError, PermissionError) as exc:
                    self.progress(f"  跳过（无法读取）: {item.path} ({exc})")
                if idx % 200 == 0 or idx == total:
                    self.percent(idx / max(total, 1) * 100.0)
                    self.progress(f"  已写入 {idx}/{total}")
            if self.cfg.write_manifest:
                data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
                info = tarfile.TarInfo("MANIFEST.json")
                info.size = len(data)
                info.mtime = int(time.time())
                import io

                tf.addfile(info, io.BytesIO(data))
            if self.cfg.write_restore_script:
                data = self._restore_script().encode("utf-8")
                info = tarfile.TarInfo("restore.sh")
                info.size = len(data)
                info.mtime = int(time.time())
                info.mode = 0o755
                import io

                tf.addfile(info, io.BytesIO(data))

    # ------------------------------------------------------------------
    def _build_manifest(self, scan: ScanResult, archive_path: Path) -> dict:
        projects = sorted({str(p) for p in scan.projects})
        entries = []
        for item in scan.files:
            try:
                size = item.path.stat().st_size
            except OSError:
                size = 0
            entries.append(
                {
                    "arcname": self._arcname(item),
                    "source": str(item.path),
                    "kind": item.kind,
                    "size": size,
                    "project_root": str(item.project_root) if item.project_root else None,
                }
            )
        return {
            "tool": "OPI-Backuper",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "archive": archive_path.name,
            "archive_format": self.cfg.archive_format,
            "scan_roots": [str(r) for r in self.cfg.expanded_scan_roots()],
            "projects": projects,
            "file_count": len(entries),
            "total_bytes": scan.total_bytes,
            "skipped_dirs": scan.skipped_dirs,
            "skipped_files": scan.skipped_files,
            "files": entries,
        }

    def _restore_script(self) -> str:
        return """#!/usr/bin/env bash
# OPI-Backuper 还原脚本
# 用法: ./restore.sh [目标目录]   （默认还原到当前目录）
set -euo pipefail
DEST="${1:-.}"
mkdir -p "$DEST"
echo "还原到: $DEST"
# 若压缩包内保留了绝对路径结构，可直接解压到 / 以恢复原位置
# 否则解压到 $DEST 后按 MANIFEST.json 中的 source 字段手动放置
echo "提示: 查看 MANIFEST.json 可获知每个文件在原始系统中的位置。"
"""

    @staticmethod
    def _ratio(original: int, packed: int) -> str:
        if original <= 0:
            return "n/a"
        return f"{packed / original * 100:.1f}%"
