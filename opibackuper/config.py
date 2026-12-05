"""配置模型与默认规则。

配置以 JSON 保存，便于人工编辑与版本管理。所有路径均支持 ``~`` 展开。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List

CONFIG_VERSION = 1

# ---------------------------------------------------------------------------
# 默认排除规则
# ---------------------------------------------------------------------------

# 目录名精确匹配（不区分大小写）
DEFAULT_EXCLUDE_DIRS: List[str] = [
    # 版本控制内部数据（体积大且可重新拉取）
    ".git",
    ".svn",
    ".hg",
    # Python
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".venv",
    "venv",
    "env",
    ".eggs",
    "site-packages",
    "node_modules",
    ".ipynb_checkpoints",
    # 编译 / 构建产物
    "build",
    "dist",
    "target",
    "cmake-build-debug",
    "cmake-build-release",
    "CMakeFiles",
    "devel",
    "install",
    "log",
    "logs",
    ".cache",
    ".ccache",
    ".gradle",
    ".idea",
    ".vscode",
    ".vs",
    # 系统 / 桌面缓存
    ".local",
    ".config",
    ".npm",
    ".cargo",
    ".rustup",
    ".conda",
    ".Trash",
    ".Trash-1000",
    "snap",
    "lost+found",
    "proc",
    "sys",
    "dev",
    "run",
    "tmp",
    "var",
    "usr",
    "lib",
    "lib64",
    "boot",
    "etc",
    "opt",
    "srv",
    "media",
    "mnt",
    "sbin",
    "bin",
]

# 文件名 / 后缀精确匹配（不区分大小写）
DEFAULT_EXCLUDE_FILES: List[str] = [
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    ".directory",
    "core",
    "core.*",
]

# 后缀匹配（不区分大小写）
DEFAULT_EXCLUDE_EXTS: List[str] = [
    # 编译中间产物
    ".o",
    ".obj",
    ".a",
    ".lib",
    ".so",
    ".so.*",
    ".dylib",
    ".dll",
    ".pdb",
    ".ilk",
    ".exp",
    ".pyc",
    ".pyo",
    ".class",
    ".jar",
    ".wasm",
    # 日志 / 临时
    ".log",
    ".tmp",
    ".temp",
    ".swp",
    ".swo",
    ".bak",
    ".orig",
    ".rej",
    # 大体积二进制 / 镜像
    ".iso",
    ".img",
    ".bin",
    ".raw",
    ".vmdk",
    ".qcow2",
    ".dmg",
    ".exe",
    ".msi",
    ".deb",
    ".rpm",
    ".apk",
    ".AppImage",
    # 媒体（默认不备份，可在界面中开启）
    ".mp4",
    ".mkv",
    ".avi",
    ".mov",
    ".flv",
    ".wav",
    ".mp3",
    ".flac",
    # 压缩包（避免重复打包）
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".7z",
    ".rar",
    ".gz",
    ".xz",
    ".bz2",
]

# 文档类后缀（用于“文档类别”）
DEFAULT_DOC_EXTS: List[str] = [
    ".md",
    ".markdown",
    ".rst",
    ".txt",
    ".pdf",
    ".doc",
    ".docx",
    ".odt",
    ".rtf",
    ".tex",
    ".org",
    ".adoc",
    ".csv",
    ".xlsx",
    ".xls",
    ".pptx",
    ".ppt",
]

# 项目标志文件：命中即视为“项目根”
DEFAULT_PROJECT_MARKERS: List[str] = [
    ".git",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "Pipfile",
    "poetry.lock",
    "Cargo.toml",
    "go.mod",
    "CMakeLists.txt",
    "Makefile",
    "meson.build",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "platformio.ini",
    "package.xml",  # ROS
    "colcon.meta",
    "*.sln",
    "*.csproj",
    "*.vcxproj",
    "*.ino",
    "*.uproject",
]

# 默认扫描根目录（Linux 家目录常见位置）
DEFAULT_SCAN_ROOTS: List[str] = [
    "~",
    "~/Desktop",
    "~/Documents",
    "~/Downloads",
    "~/project",
    "~/projects",
    "~/workspace",
    "~/catkin_ws",
    "~/ros_ws",
    "~/src",
]


@dataclass
class Config:
    """备份配置。"""

    version: int = CONFIG_VERSION

    # 扫描根目录
    scan_roots: List[str] = field(default_factory=lambda: list(DEFAULT_SCAN_ROOTS))

    # 输出目录（压缩包存放位置）
    output_dir: str = "~/opi-backups"

    # 压缩包命名前缀
    archive_prefix: str = "opi-backup"

    # 压缩格式：zip / tar.gz
    archive_format: str = "zip"

    # 压缩级别 0-9（zip 有效）
    compression_level: int = 6

    # 单文件大小上限（MB），0 表示不限制
    max_file_size_mb: int = 200

    # 是否包含文档类别
    include_docs: bool = True
    # 是否包含项目类别
    include_projects: bool = True
    # 是否包含散落的文档文件（不在项目内的 .md 等）
    include_loose_docs: bool = True

    # 文档后缀
    doc_exts: List[str] = field(default_factory=lambda: list(DEFAULT_DOC_EXTS))

    # 项目标志文件
    project_markers: List[str] = field(default_factory=lambda: list(DEFAULT_PROJECT_MARKERS))

    # 排除规则
    exclude_dirs: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_DIRS))
    exclude_files: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_FILES))
    exclude_exts: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_EXTS))

    # 用户自定义额外排除（glob，相对扫描根）
    extra_excludes: List[str] = field(default_factory=list)

    # 用户自定义额外包含（glob，强制包含，即使命中排除规则）
    extra_includes: List[str] = field(default_factory=list)

    # 是否跟随符号链接
    follow_symlinks: bool = False

    # 是否在压缩包内保留绝对路径结构（False 时按扫描根相对路径）
    keep_absolute_layout: bool = False

    # 是否生成清单文件 manifest.json
    write_manifest: bool = True

    # 是否生成还原脚本 restore.sh
    write_restore_script: bool = True

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Config":
        cfg = cls()
        for key, value in (data or {}).items():
            if hasattr(cfg, key):
                setattr(cfg, key, value)
        return cfg

    def save(self, path: str | os.PathLike[str]) -> None:
        p = Path(os.path.expanduser(str(path)))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "Config":
        p = Path(os.path.expanduser(str(path)))
        if not p.exists():
            return cls()
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls.from_dict(data)

    # ------------------------------------------------------------------
    # 便捷方法
    # ------------------------------------------------------------------
    def expanded_scan_roots(self) -> List[Path]:
        roots: List[Path] = []
        seen = set()
        for r in self.scan_roots:
            p = Path(os.path.expanduser(r)).resolve()
            if p.exists() and p.is_dir() and str(p) not in seen:
                seen.add(str(p))
                roots.append(p)
        return roots

    def expanded_output_dir(self) -> Path:
        return Path(os.path.expanduser(self.output_dir)).resolve()


def default_config_path() -> Path:
    """默认配置文件位置：~/.config/opi-backuper/config.json"""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "opi-backuper" / "config.json"
