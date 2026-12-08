"""V2 配置：本地位置、备份方案、提醒、空间约束与 V1 自动迁移。"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import DirType, Scheme, SourceDir

CONFIG_VERSION = 2

DEFAULT_EXCLUDE_DIRS: List[str] = [
    ".git", ".svn", ".hg", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", ".nox", ".venv", "venv", "env", ".eggs", "site-packages", "node_modules",
    ".ipynb_checkpoints", "build", "dist", "target", "cmake-build-debug",
    "cmake-build-release", "CMakeFiles", "devel", "install", "log", "logs", ".cache",
    ".ccache", ".gradle", ".idea", ".vscode", ".vs", ".local", ".config", ".npm",
    ".cargo", ".rustup", ".conda", ".Trash", ".Trash-1000", "snap", "lost+found",
    "proc", "sys", "dev", "run", "tmp", "var", "usr", "lib", "lib64", "boot",
    "etc", "opt", "srv", "media", "mnt", "sbin", "bin",
]

DEFAULT_EXCLUDE_FILES: List[str] = [
    ".DS_Store", "Thumbs.db", "desktop.ini", ".directory", "core", "core.*",
]

DEFAULT_EXCLUDE_EXTS: List[str] = [
    ".o", ".obj", ".a", ".lib", ".so", ".dylib", ".dll", ".pdb", ".ilk", ".exp",
    ".pyc", ".pyo", ".class", ".jar", ".wasm", ".log", ".tmp", ".temp", ".swp",
    ".swo", ".bak", ".orig", ".rej", ".iso", ".img", ".bin", ".raw", ".vmdk",
    ".qcow2", ".dmg", ".exe", ".msi", ".deb", ".rpm", ".apk", ".AppImage",
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".wav", ".mp3", ".flac", ".zip",
    ".tar", ".tar.gz", ".tgz", ".7z", ".rar", ".gz", ".xz", ".bz2",
]

DEFAULT_SOURCE_DIRS: List[SourceDir] = [
    SourceDir("~/project", DirType.PROJECT_SOURCE),
    SourceDir("~/projects", DirType.PROJECT_SOURCE),
    SourceDir("~/workspace", DirType.PROJECT_SOURCE),
    SourceDir("~/src", DirType.PROJECT_SOURCE),
    SourceDir("~/catkin_ws", DirType.PROJECT_SOURCE),
    SourceDir("~/ros_ws", DirType.PROJECT_SOURCE),
    SourceDir("~/Documents", DirType.DOC),
    SourceDir("~/Desktop", DirType.DOC),
]


def _builtin_schemes() -> List[Scheme]:
    base = [
        SourceDir("~/project", DirType.PROJECT_SOURCE),
        SourceDir("~/projects", DirType.PROJECT_SOURCE),
        SourceDir("~/workspace", DirType.PROJECT_SOURCE),
        SourceDir("~/src", DirType.PROJECT_SOURCE),
        SourceDir("~/catkin_ws", DirType.PROJECT_SOURCE),
        SourceDir("~/ros_ws", DirType.PROJECT_SOURCE),
        SourceDir("~/Documents", DirType.DOC),
        SourceDir("~/Desktop", DirType.DOC),
    ]
    return [
        Scheme(
            name="项目源码+文档方案",
            source_dirs=list(base),
            include_version=True,
            include_env_summary=False,
            exclude_dirs=list(DEFAULT_EXCLUDE_DIRS),
            exclude_files=list(DEFAULT_EXCLUDE_FILES),
            exclude_exts=list(DEFAULT_EXCLUDE_EXTS),
            is_default=True,
        ),
        Scheme(
            name="项目完整方案",
            source_dirs=list(base)
            + [SourceDir("~/Downloads", DirType.INSTALLER), SourceDir("~/.local", DirType.DEPENDENCY)],
            include_version=True,
            include_env_summary=True,
            exclude_dirs=list(DEFAULT_EXCLUDE_DIRS),
            exclude_files=list(DEFAULT_EXCLUDE_FILES),
            exclude_exts=list(DEFAULT_EXCLUDE_EXTS),
        ),
        Scheme(
            name="安装包与版本快照方案",
            source_dirs=[SourceDir("~/Downloads", DirType.INSTALLER)],
            include_version=True,
            include_env_summary=True,
            exclude_dirs=list(DEFAULT_EXCLUDE_DIRS),
            exclude_files=list(DEFAULT_EXCLUDE_FILES),
            exclude_exts=list(DEFAULT_EXCLUDE_EXTS),
        ),
    ]


@dataclass
class ReminderConfig:
    enabled: bool = True
    weekday: int = 3
    time: str = "23:00"
    last_prompt_date: str = ""
    missed_prompt: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "weekday": self.weekday,
            "time": self.time,
            "last_prompt_date": self.last_prompt_date,
            "missed_prompt": self.missed_prompt,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReminderConfig":
        return cls(
            enabled=bool(data.get("enabled", True)),
            weekday=int(data.get("weekday", 3)),
            time=str(data.get("time", "23:00")),
            last_prompt_date=str(data.get("last_prompt_date", "")),
            missed_prompt=bool(data.get("missed_prompt", False)),
        )


@dataclass
class SpaceConfig:
    budget_ratio: float = 0.5
    min_free_mb: int = 512
    decision_timeout_seconds: int = 600

    @property
    def min_free_bytes(self) -> int:
        return max(0, int(self.min_free_mb)) * 1024 * 1024

    def to_dict(self) -> Dict[str, Any]:
        return {
            "budget_ratio": self.budget_ratio,
            "min_free_mb": self.min_free_mb,
            "decision_timeout_seconds": self.decision_timeout_seconds,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SpaceConfig":
        try:
            ratio = float(data.get("budget_ratio", 0.5))
        except (TypeError, ValueError):
            ratio = 0.5
        try:
            minimum = int(data.get("min_free_mb", 512))
        except (TypeError, ValueError):
            minimum = 512
        try:
            timeout = int(data.get("decision_timeout_seconds", 600))
        except (TypeError, ValueError):
            timeout = 600
        return cls(budget_ratio=ratio, min_free_mb=minimum, decision_timeout_seconds=timeout)


@dataclass
class Config:
    version: int = CONFIG_VERSION
    backup_root: str = "~/opi-backups"
    import_root: str = "~/opi-backups"
    schemes: List[Scheme] = field(default_factory=_builtin_schemes)
    active_scheme: str = "项目源码+文档方案"
    archive_format: str = "zip"
    compression_level: int = 6
    max_file_size_mb: int = 0
    follow_symlinks: bool = False
    reminder: ReminderConfig = field(default_factory=ReminderConfig)
    space: SpaceConfig = field(default_factory=SpaceConfig)
    audit_log: str = ""
    session: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "backup_root": self.backup_root,
            "import_root": self.import_root,
            "schemes": [s.to_dict() for s in self.schemes],
            "active_scheme": self.active_scheme,
            "archive_format": self.archive_format,
            "compression_level": self.compression_level,
            "max_file_size_mb": self.max_file_size_mb,
            "follow_symlinks": self.follow_symlinks,
            "reminder": self.reminder.to_dict(),
            "space": self.space.to_dict(),
            "audit_log": self.audit_log,
            "session": dict(self.session),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Config":
        data = dict(data or {})
        version = data.get("version", 1)
        try:
            version = int(version)
        except (TypeError, ValueError):
            version = 1
        if version < CONFIG_VERSION or not data.get("schemes"):
            return cls._migrate_v1(data)
        schemes = [Scheme.from_dict(d) for d in data.get("schemes", []) if isinstance(d, dict)]
        if not schemes:
            schemes = _builtin_schemes()
        reminder_data = data.get("reminder", {})
        space_data = data.get("space", {})
        try:
            level = int(data.get("compression_level", 6))
        except (TypeError, ValueError):
            level = 6
        try:
            max_size = int(data.get("max_file_size_mb", 0))
        except (TypeError, ValueError):
            max_size = 0
        fmt = str(data.get("archive_format", "zip")).lower()
        if fmt not in ("zip", "tar.gz"):
            fmt = "zip"
        return cls(
            version=CONFIG_VERSION,
            backup_root=str(data.get("backup_root", "~/opi-backups")),
            import_root=str(data.get("import_root", "~/opi-backups")),
            schemes=schemes,
            active_scheme=str(data.get("active_scheme", schemes[0].name)),
            archive_format=fmt,
            compression_level=level,
            max_file_size_mb=max_size,
            follow_symlinks=bool(data.get("follow_symlinks", False)),
            reminder=ReminderConfig.from_dict(reminder_data if isinstance(reminder_data, dict) else {}),
            space=SpaceConfig.from_dict(space_data if isinstance(space_data, dict) else {}),
            audit_log=str(data.get("audit_log", "")),
            session=dict(data.get("session", {})) if isinstance(data.get("session", {}), dict) else {},
        )

    @classmethod
    def _migrate_v1(cls, old: Dict[str, Any]) -> "Config":
        roots = [str(x) for x in old.get("scan_roots", []) if x]
        if not roots:
            roots = ["~"]
        source_dirs: List[SourceDir] = []
        seen = set()
        for root in roots:
            if root in seen:
                continue
            seen.add(root)
            kind = DirType.DOC if root.rstrip("/").endswith(("Documents", "Desktop")) else DirType.PROJECT_SOURCE
            source_dirs.append(SourceDir(root, kind))
        for extra in ("~/Documents", "~/Desktop"):
            if extra not in seen:
                source_dirs.append(SourceDir(extra, DirType.DOC))
                seen.add(extra)
        scheme = Scheme(
            name="迁移方案 V1",
            source_dirs=source_dirs,
            include_version=True,
            include_env_summary=False,
            exclude_dirs=[str(x) for x in old.get("exclude_dirs", [])] or list(DEFAULT_EXCLUDE_DIRS),
            exclude_files=[str(x) for x in old.get("exclude_files", [])] or list(DEFAULT_EXCLUDE_FILES),
            exclude_exts=[str(x) for x in old.get("exclude_exts", [])] or list(DEFAULT_EXCLUDE_EXTS),
            extra_excludes=[str(x) for x in old.get("extra_excludes", [])],
            extra_includes=[str(x) for x in old.get("extra_includes", [])],
            archive_prefix=str(old.get("archive_prefix", "opi-backup")),
            write_restore_notes=True,
            is_default=True,
        )
        fmt = str(old.get("archive_format", "zip")).lower()
        if fmt not in ("zip", "tar.gz"):
            fmt = "zip"
        try:
            level = int(old.get("compression_level", 6))
        except (TypeError, ValueError):
            level = 6
        try:
            max_size = int(old.get("max_file_size_mb", 0))
        except (TypeError, ValueError):
            max_size = 0
        output = str(old.get("output_dir", "~/opi-backups"))
        return cls(
            version=CONFIG_VERSION,
            backup_root=output,
            import_root=output,
            schemes=[scheme],
            active_scheme=scheme.name,
            archive_format=fmt,
            compression_level=level,
            max_file_size_mb=max_size,
            follow_symlinks=bool(old.get("follow_symlinks", False)),
            reminder=ReminderConfig(),
            space=SpaceConfig(),
            audit_log="",
            session={},
        )

    def get_active_scheme(self) -> Scheme:
        for scheme in self.schemes:
            if scheme.name == self.active_scheme:
                return scheme
        for scheme in self.schemes:
            if scheme.is_default:
                return scheme
        if not self.schemes:
            self.schemes = _builtin_schemes()
        return self.schemes[0]

    def expanded_backup_root(self) -> Path:
        return Path(os.path.expanduser(self.backup_root)).resolve()

    def expanded_import_root(self) -> Path:
        return Path(os.path.expanduser(self.import_root)).resolve()

    def source_paths(self, scheme=None) -> List[Path]:
        scheme = scheme or self.get_active_scheme()
        return [Path(os.path.expanduser(s.path)).resolve() for s in scheme.source_dirs]

    @staticmethod
    def _path_overlaps(a: Path, b: Path) -> bool:
        try:
            a.relative_to(b)
            return True
        except ValueError:
            pass
        try:
            b.relative_to(a)
            return True
        except ValueError:
            return False

    def validate_active_paths(self) -> None:
        backup = self.expanded_backup_root()
        for source in self.source_paths():
            if self._path_overlaps(source, backup):
                raise ValueError(
                    f"源目录与备份根目录不允许重叠: 源={source}, 备份根目录={backup}"
                )

    def audit_log_path(self) -> Path:
        if self.audit_log:
            return Path(os.path.expanduser(self.audit_log)).resolve()
        return default_config_path().parent / "audit.jsonl"

    def save(self, path: str | os.PathLike[str]) -> None:
        p = Path(os.path.expanduser(str(path)))
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, str(p))
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "Config":
        p = Path(os.path.expanduser(str(path)))
        if not p.exists():
            return cls()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls.from_dict(data)


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "opi-backuper" / "config.json"
