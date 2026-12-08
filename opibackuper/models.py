"""V1.2 数据模型：方案、目录类型、扫描结果、包元数据与报告。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class DirType(str, Enum):
    """备份方案中的目录类型，决定内容是否进入降级包。"""

    PROJECT_SOURCE = "project_source"
    DOC = "doc"
    CONFIG = "config"
    DEPENDENCY = "dependency"
    INSTALLER = "installer"

    @property
    def in_degraded(self) -> bool:
        return self in (DirType.PROJECT_SOURCE, DirType.DOC)


class PackageType(str, Enum):
    NORMAL = "normal"
    DEGRADED = "degraded"
    INCOMPLETE = "incomplete"


class Trigger(str, Enum):
    USER = "user"
    TIMEOUT = "timeout"
    NORMAL = "normal"
    ABORT = "abort"


@dataclass
class SourceDir:
    """方案中的一个源目录，路径为 ``~`` 下路径。"""

    path: str
    kind: DirType = DirType.PROJECT_SOURCE

    def to_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "kind": self.kind.value}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourceDir":
        raw = str(data.get("path", "~"))
        try:
            kind = DirType(str(data.get("kind", DirType.PROJECT_SOURCE.value)))
        except ValueError:
            kind = DirType.PROJECT_SOURCE
        return cls(path=raw, kind=kind)


@dataclass
class Scheme:
    """备份方案。内容分类以 source_dirs 的目录类型为准。"""

    name: str
    source_dirs: List[SourceDir] = field(default_factory=list)
    include_version: bool = True
    include_env_summary: bool = False
    exclude_dirs: List[str] = field(default_factory=list)
    exclude_files: List[str] = field(default_factory=list)
    exclude_exts: List[str] = field(default_factory=list)
    extra_excludes: List[str] = field(default_factory=list)
    extra_includes: List[str] = field(default_factory=list)
    archive_prefix: str = "opi-backup"
    write_restore_notes: bool = True
    exclude_home_dotfiles: bool = True
    is_default: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "source_dirs": [d.to_dict() for d in self.source_dirs],
            "include_version": self.include_version,
            "include_env_summary": self.include_env_summary,
            "exclude_dirs": list(self.exclude_dirs),
            "exclude_files": list(self.exclude_files),
            "exclude_exts": list(self.exclude_exts),
            "extra_excludes": list(self.extra_excludes),
            "extra_includes": list(self.extra_includes),
            "archive_prefix": self.archive_prefix,
            "write_restore_notes": self.write_restore_notes,
            "exclude_home_dotfiles": self.exclude_home_dotfiles,
            "is_default": self.is_default,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Scheme":
        return cls(
            name=str(data.get("name", "默认方案")),
            source_dirs=[SourceDir.from_dict(d) for d in data.get("source_dirs", []) if isinstance(d, dict)],
            include_version=bool(data.get("include_version", True)),
            include_env_summary=bool(data.get("include_env_summary", False)),
            exclude_dirs=[str(x) for x in data.get("exclude_dirs", [])],
            exclude_files=[str(x) for x in data.get("exclude_files", [])],
            exclude_exts=[str(x) for x in data.get("exclude_exts", [])],
            extra_excludes=[str(x) for x in data.get("extra_excludes", [])],
            extra_includes=[str(x) for x in data.get("extra_includes", [])],
            archive_prefix=str(data.get("archive_prefix", "opi-backup")),
            write_restore_notes=bool(data.get("write_restore_notes", True)),
            exclude_home_dotfiles=bool(data.get("exclude_home_dotfiles", True)),
            is_default=bool(data.get("is_default", False)),
        )


@dataclass
class Counts:
    files: int = 0
    bytes: int = 0

    def add(self, size: int) -> None:
        self.files += 1
        self.bytes += max(0, int(size))

    def to_dict(self) -> Dict[str, Any]:
        return {"files": self.files, "bytes": self.bytes}


@dataclass
class ScanEntry:
    path: Path
    rel: str
    kind: DirType
    size: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rel": self.rel,
            "source": str(self.path),
            "kind": self.kind.value,
            "size": self.size,
        }


@dataclass
class ScanResult:
    normal: Counts = field(default_factory=Counts)
    degraded: Counts = field(default_factory=Counts)
    entries: List[ScanEntry] = field(default_factory=list)
    empty_dirs: List[str] = field(default_factory=list)
    excluded: List[str] = field(default_factory=list)
    anomalies: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def normal_estimate(self) -> int:
        return self.normal.bytes

    @property
    def degraded_estimate(self) -> int:
        return self.degraded.bytes

    def entries_for(self, package_type: PackageType) -> List[ScanEntry]:
        if package_type == PackageType.DEGRADED:
            return [e for e in self.entries if e.kind.in_degraded]
        return list(self.entries)


@dataclass
class FileHash:
    rel: str
    sha256: str
    size: int

    def to_dict(self) -> Dict[str, Any]:
        return {"rel": self.rel, "sha256": self.sha256, "size": self.size}


@dataclass
class PackageMeta:
    package_type: PackageType
    created_at: str
    host: str
    scheme_name: str
    source_home: str
    archive_name: str
    file_count: int
    total_bytes: int
    file_hashes: List[FileHash] = field(default_factory=list)
    empty_dirs: List[str] = field(default_factory=list)
    excluded_summary: Dict[str, Any] = field(default_factory=dict)
    anomalies: List[str] = field(default_factory=list)
    trigger: Trigger = Trigger.NORMAL
    degraded_reason: str = ""
    version_records: Dict[str, str] = field(default_factory=dict)
    installer_index: List[Dict[str, Any]] = field(default_factory=list)
    exclude_rules: Dict[str, Any] = field(default_factory=dict)
    restore_notes: str = ""
    content_sha256: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool": "OPI-Backuper",
            "schema_version": 2,
            "package_type": self.package_type.value,
            "created_at": self.created_at,
            "host": self.host,
            "scheme_name": self.scheme_name,
            "source_home": self.source_home,
            "archive_name": self.archive_name,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "files": [h.to_dict() for h in self.file_hashes],
            "empty_dirs": list(self.empty_dirs),
            "excluded_summary": dict(self.excluded_summary),
            "anomalies": list(self.anomalies),
            "trigger": self.trigger.value,
            "degraded_reason": self.degraded_reason,
            "version_records": dict(self.version_records),
            "installer_index": list(self.installer_index),
            "exclude_rules": dict(self.exclude_rules),
            "restore_notes": self.restore_notes,
            "content_sha256": self.content_sha256,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PackageMeta":
        try:
            package_type = PackageType(str(data.get("package_type", PackageType.NORMAL.value)))
        except ValueError:
            package_type = PackageType.NORMAL
        try:
            trigger = Trigger(str(data.get("trigger", Trigger.NORMAL.value)))
        except ValueError:
            trigger = Trigger.NORMAL
        return cls(
            package_type=package_type,
            created_at=str(data.get("created_at", "")),
            host=str(data.get("host", "")),
            scheme_name=str(data.get("scheme_name", "")),
            source_home=str(data.get("source_home", "")),
            archive_name=str(data.get("archive_name", "")),
            file_count=int(data.get("file_count", 0)),
            total_bytes=int(data.get("total_bytes", 0)),
            file_hashes=[
                FileHash(
                    rel=str(d.get("rel", "")),
                    sha256=str(d.get("sha256", "")),
                    size=int(d.get("size", 0)),
                )
                for d in data.get("files", [])
                if isinstance(d, dict)
            ],
            empty_dirs=[str(x) for x in data.get("empty_dirs", [])],
            excluded_summary=dict(data.get("excluded_summary", {})),
            anomalies=[str(x) for x in data.get("anomalies", [])],
            trigger=trigger,
            degraded_reason=str(data.get("degraded_reason", "")),
            version_records=dict(data.get("version_records", {})),
            installer_index=[dict(d) for d in data.get("installer_index", []) if isinstance(d, dict)],
            exclude_rules=dict(data.get("exclude_rules", {})),
            restore_notes=str(data.get("restore_notes", "")),
            content_sha256=str(data.get("content_sha256", "")),
        )


@dataclass
class SpaceSnapshot:
    path: str
    free_bytes: int
    budget_bytes: int
    min_free_bytes: int
    normal_estimate: int = 0
    degraded_estimate: int = 0

    @property
    def normal_ok(self) -> bool:
        return self.normal_estimate <= self.budget_bytes

    @property
    def degraded_ok(self) -> bool:
        return self.degraded_estimate <= self.budget_bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "free_bytes": self.free_bytes,
            "budget_bytes": self.budget_bytes,
            "min_free_bytes": self.min_free_bytes,
            "normal_estimate": self.normal_estimate,
            "degraded_estimate": self.degraded_estimate,
            "normal_ok": self.normal_ok,
            "degraded_ok": self.degraded_ok,
        }


@dataclass
class BackupReport:
    archive_path: Optional[Path]
    package_type: PackageType
    trigger: Trigger
    file_count: int
    total_bytes: int
    archive_bytes: int
    archive_sha256: str
    duration_s: float
    snapshots: List[SpaceSnapshot] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "archive_path": str(self.archive_path) if self.archive_path else None,
            "package_type": self.package_type.value,
            "trigger": self.trigger.value,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "archive_bytes": self.archive_bytes,
            "archive_sha256": self.archive_sha256,
            "duration_s": self.duration_s,
            "space_snapshots": [s.to_dict() for s in self.snapshots],
            "errors": list(self.errors),
            "created_at": self.created_at,
        }


@dataclass
class RestoreAction:
    rel: str
    action: str
    detail: str = ""


@dataclass
class RestoreReport:
    package_path: Path
    package_type: PackageType
    target_root: Path
    restored: int = 0
    skipped: int = 0
    overwritten: int = 0
    renamed: int = 0
    failed: List[str] = field(default_factory=list)
    conflicts: List[RestoreAction] = field(default_factory=list)
    self_install_hint: str = ""
    missing_notice: List[str] = field(default_factory=list)
    rollback_done: bool = False
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "package_path": str(self.package_path),
            "package_type": self.package_type.value,
            "target_root": str(self.target_root),
            "restored": self.restored,
            "skipped": self.skipped,
            "overwritten": self.overwritten,
            "renamed": self.renamed,
            "failed": list(self.failed),
            "conflicts": [{"rel": a.rel, "action": a.action, "detail": a.detail} for a in self.conflicts],
            "self_install_hint": self.self_install_hint,
            "missing_notice": list(self.missing_notice),
            "rollback_done": self.rollback_done,
            "created_at": self.created_at,
        }


def format_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(max(0, int(n)))
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{n} B"
