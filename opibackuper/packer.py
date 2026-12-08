"""V1.2 打包器：临时文件、原子改名、双哈希、不完整包保留。"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import tarfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import Config
from .models import (
    BackupReport,
    FileHash,
    PackageMeta,
    PackageType,
    ScanResult,
    Trigger,
)
from .space import SpaceExhausted, SpaceMonitor

ProgressCb = Optional[Callable[[str], None]]
PercentCb = Optional[Callable[[float], None]]


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Packer:
    def __init__(
        self,
        config: Config,
        scheme,
        scan: ScanResult,
        monitor: SpaceMonitor,
        package_type: PackageType,
        trigger: Trigger,
        progress: ProgressCb = None,
        percent: PercentCb = None,
        degraded_reason: str = "",
    ) -> None:
        self.cfg = config
        self.scheme = scheme
        self.scan = scan
        self.monitor = monitor
        self.package_type = package_type
        self.trigger = trigger
        self.degraded_reason = degraded_reason
        self.progress = progress or (lambda _m: None)
        self.percent = percent or (lambda _p: None)

    # ------------------------------------------------------------------
    def _archive_name(self) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if hasattr(os, "uname"):
            host = os.uname().nodename
        else:
            host = os.environ.get("COMPUTERNAME", "host")
        host = "".join(c for c in host if c.isalnum() or c in "-_") or "host"
        ext = "tar.gz" if self.cfg.archive_format == "tar.gz" else "zip"
        marker = "-降级" if self.package_type == PackageType.DEGRADED else ""
        return f"{self.scheme.archive_prefix}-{host}-{stamp}{marker}.{ext}"

    def _version_records(self) -> Dict[str, str]:
        records: Dict[str, str] = {
            "python": platform.python_version(),
            "platform": platform.platform(),
        }
        if hasattr(os, "uname"):
            info = os.uname()
            records["kernel"] = f"{info.sysname} {info.release}"
        if self.scheme.include_env_summary:
            keys = ["PATH", "HOME", "LANG", "PYTHONPATH", "ROS_DISTRO", "ROS_MASTER_URI"]
            records["env_keys"] = ",".join(k for k in keys if k in os.environ)
        return records

    def _installer_index(self, hashes: List[FileHash]) -> List[Dict[str, object]]:
        by_rel = {h.rel: h for h in hashes}
        index: List[Dict[str, object]] = []
        for entry in self.scan.entries:
            if entry.kind.value != "installer":
                continue
            h = by_rel.get(entry.rel)
            index.append(
                {
                    "rel": entry.rel,
                    "name": Path(entry.rel).name,
                    "size": entry.size,
                    "sha256": h.sha256 if h else "",
                    "install_command": "仅供人工参考，程序不执行",
                }
            )
        return index

    def _restore_notes(self) -> str:
        return (
            "OPI-Backuper 恢复说明\n"
            "1. 备份包由用户手动从网盘下载到本地后导入。\n"
            "2. 恢复时请选择目标目录，程序按相对 ~ 的路径重建，不会默认覆盖家目录。\n"
            "3. 正常包中的软件版本与安装包索引仅供人工参考，程序不执行第三方安装。\n"
            "4. 如恢复后本软件缺失，请自行在源码目录执行 pip install -e .；程序不会自动执行。\n"
            "5. 不完整包仅供人工查看和提取，不可用于正式一键恢复。\n"
        )

    def _build_meta(self, entries, hashes: List[FileHash]) -> PackageMeta:
        return PackageMeta(
            package_type=self.package_type,
            created_at=datetime.now().isoformat(timespec="seconds"),
            host=platform.node() or "host",
            scheme_name=self.scheme.name,
            source_home=str(Path.home()),
            archive_name="",
            file_count=len(entries),
            total_bytes=sum(e.size for e in entries),
            file_hashes=hashes,
            empty_dirs=list(self.scan.empty_dirs),
            excluded_summary={
                "excluded_count": len(self.scan.excluded),
                "sample": list(self.scan.excluded[:20]),
            },
            anomalies=list(self.scan.anomalies),
            trigger=self.trigger,
            degraded_reason=self.degraded_reason,
            version_records=self._version_records() if self.package_type == PackageType.NORMAL else {},
            installer_index=self._installer_index(hashes) if self.package_type == PackageType.NORMAL else [],
            exclude_rules={
                "exclude_dirs": list(self.scheme.exclude_dirs),
                "exclude_files": list(self.scheme.exclude_files),
                "exclude_exts": list(self.scheme.exclude_exts),
                "extra_excludes": list(self.scheme.extra_excludes),
                "extra_includes": list(self.scheme.extra_includes),
            },
            restore_notes=self._restore_notes() if self.scheme.write_restore_notes else "",
        )

    # ------------------------------------------------------------------
    def pack(self) -> BackupReport:
        started = time.time()
        out_dir = self.cfg.expanded_backup_root()
        out_dir.mkdir(parents=True, exist_ok=True)
        archive_name = self._archive_name()
        archive_path = out_dir / archive_name
        tmp_path = out_dir / (archive_name + ".tmp")

        entries = self.scan.entries_for(self.package_type)
        self.progress(f"[打包] 包类型={self.package_type.value}，文件数={len(entries)}")
        hashes: List[FileHash] = []
        for idx, entry in enumerate(entries, 1):
            try:
                digest = sha256_of_file(entry.path)
            except OSError as exc:
                self.progress(f"[打包] 无法计算哈希，跳过: {entry.rel} ({exc})")
                continue
            hashes.append(FileHash(rel=entry.rel, sha256=digest, size=entry.size))
            if idx % 200 == 0:
                self.progress(f"[打包] 哈希进度 {idx}/{len(entries)}")

        hash_rels = {h.rel for h in hashes}
        valid_entries = [e for e in entries if e.rel in hash_rels]
        meta = self._build_meta(valid_entries, hashes)
        meta.archive_name = archive_name
        manifest_text = json.dumps(meta.to_dict(), ensure_ascii=False, indent=2)

        errors: List[str] = []
        try:
            if self.cfg.archive_format == "tar.gz":
                self._write_tar(tmp_path, valid_entries, manifest_text)
            else:
                self._write_zip(tmp_path, valid_entries, manifest_text)
            self.monitor.check_during_write("写入完成复核")
            tmp_path.replace(archive_path)
        except (OSError, tarfile.TarError, zipfile.BadZipFile, SpaceExhausted) as exc:
            errors.append(str(exc))
            incomplete = out_dir / (archive_name + ".incomplete")
            try:
                if tmp_path.exists():
                    tmp_path.replace(incomplete)
            except OSError:
                incomplete = tmp_path
            failure = {
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "status": "incomplete",
                "package_type": PackageType.INCOMPLETE.value,
                "reason": str(exc),
                "partial_path": str(incomplete),
                "manifest": meta.to_dict(),
            }
            try:
                (out_dir / (archive_name + ".incomplete.json")).write_text(
                    json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                pass
            self.progress(f"[打包] 失败，已保留不完整内容: {incomplete}")
            return BackupReport(
                archive_path=incomplete,
                package_type=PackageType.INCOMPLETE,
                trigger=self.trigger,
                file_count=len(valid_entries),
                total_bytes=meta.total_bytes,
                archive_bytes=incomplete.stat().st_size if incomplete.exists() else 0,
                archive_sha256="",
                duration_s=time.time() - started,
                snapshots=list(self.monitor.snapshots),
                errors=errors,
            )

        archive_digest = sha256_of_file(archive_path)
        sha_sidecar = out_dir / (archive_name + ".sha256")
        sha_sidecar.write_text(
            json.dumps({"archive": archive_name, "sha256": archive_digest}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        manifest_sidecar = out_dir / (archive_name + ".manifest.json")
        manifest_sidecar.write_text(manifest_text, encoding="utf-8")

        self.percent(100.0)
        self.progress(f"[打包] 完成: {archive_path.name}，整包 SHA-256={archive_digest}")
        return BackupReport(
            archive_path=archive_path,
            package_type=self.package_type,
            trigger=self.trigger,
            file_count=len(valid_entries),
            total_bytes=meta.total_bytes,
            archive_bytes=archive_path.stat().st_size,
            archive_sha256=archive_digest,
            duration_s=time.time() - started,
            snapshots=list(self.monitor.snapshots),
            errors=errors,
        )

    def _write_zip(self, target: Path, entries, manifest_text: str) -> None:
        level = max(0, min(9, int(self.cfg.compression_level)))
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
            for idx, entry in enumerate(entries, 1):
                zf.write(str(entry.path), entry.rel)
                if idx % 100 == 0:
                    self.monitor.check_during_write("zip 写入监控")
                if idx % 200 == 0 or idx == len(entries):
                    self.percent(idx / max(1, len(entries)) * 100.0)
                    self.progress(f"[打包] 已写入 {idx}/{len(entries)}")
            zf.writestr("MANIFEST.json", manifest_text)
            if self.scheme.write_restore_notes:
                zf.writestr("RESTORE.txt", self._restore_notes())

    def _write_tar(self, target: Path, entries, manifest_text: str) -> None:
        import io

        with tarfile.open(target, "w:gz") as tf:
            for idx, entry in enumerate(entries, 1):
                tf.add(str(entry.path), arcname=entry.rel, recursive=False)
                if idx % 100 == 0:
                    self.monitor.check_during_write("tar 写入监控")
                if idx % 200 == 0 or idx == len(entries):
                    self.percent(idx / max(1, len(entries)) * 100.0)
                    self.progress(f"[打包] 已写入 {idx}/{len(entries)}")
            data = manifest_text.encode("utf-8")
            info = tarfile.TarInfo("MANIFEST.json")
            info.size = len(data)
            info.mtime = int(time.time())
            tf.addfile(info, io.BytesIO(data))
            if self.scheme.write_restore_notes:
                note = self._restore_notes().encode("utf-8")
                info = tarfile.TarInfo("RESTORE.txt")
                info.size = len(note)
                info.mtime = int(time.time())
                tf.addfile(info, io.BytesIO(note))
