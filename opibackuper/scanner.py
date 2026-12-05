"""扫描器：在扫描根目录下发现“项目”与“文档”，并应用排除规则。

设计要点
--------
* 项目发现：目录内命中任一“项目标志文件”即视为项目根；一旦识别为项目根，
  其子树整体纳入（但仍会应用排除规则剔除编译产物等）。
* 文档发现：散落在非项目区域的文档类文件（.md/.pdf/...）单独收集。
* 排除规则：目录名 / 文件名 / 后缀 / 用户 glob，全部不区分大小写。
* 去重：同一文件可能同时被“项目”和“文档”命中，最终按绝对路径去重。
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set

from .config import Config

ProgressCb = Optional[Callable[[str], None]]


@dataclass
class ScanItem:
    """一个待打包条目。"""

    path: Path
    kind: str  # "project" | "doc"
    root: Path  # 所属扫描根
    project_root: Optional[Path] = None  # 若属于项目，记录项目根

    @property
    def rel_to_root(self) -> str:
        try:
            return str(self.path.relative_to(self.root))
        except ValueError:
            return str(self.path)


@dataclass
class ScanResult:
    projects: List[Path] = field(default_factory=list)
    files: List[ScanItem] = field(default_factory=list)
    skipped_dirs: int = 0
    skipped_files: int = 0
    total_bytes: int = 0

    @property
    def file_count(self) -> int:
        return len(self.files)


class Scanner:
    def __init__(self, config: Config, progress: ProgressCb = None) -> None:
        self.cfg = config
        self.progress = progress or (lambda _msg: None)
        self._exclude_dirs = {d.lower() for d in config.exclude_dirs}
        self._exclude_files = [f.lower() for f in config.exclude_files]
        self._exclude_exts = [e.lower() for e in config.exclude_exts]
        self._doc_exts = {e.lower() for e in config.doc_exts}
        self._markers = [m.lower() for m in config.project_markers]
        self._extra_excludes = [g.lower() for g in config.extra_excludes]
        self._extra_includes = [g.lower() for g in config.extra_includes]
        self._max_bytes = config.max_file_size_mb * 1024 * 1024 if config.max_file_size_mb > 0 else 0

    # ------------------------------------------------------------------
    # 规则判断
    # ------------------------------------------------------------------
    def _is_excluded_dir(self, name: str, rel: str) -> bool:
        low = name.lower()
        if low in self._exclude_dirs:
            return True
        rel_low = rel.replace("\\", "/").lower()
        for pat in self._extra_excludes:
            if fnmatch.fnmatch(rel_low, pat) or fnmatch.fnmatch(low, pat):
                return True
        return False

    def _is_excluded_file(self, name: str, rel: str) -> bool:
        low = name.lower()
        for pat in self._exclude_files:
            if fnmatch.fnmatch(low, pat):
                return True
        for ext in self._exclude_exts:
            if low.endswith(ext):
                return True
        rel_low = rel.replace("\\", "/").lower()
        for pat in self._extra_excludes:
            if fnmatch.fnmatch(rel_low, pat) or fnmatch.fnmatch(low, pat):
                return True
        return False

    def _is_forced_include(self, name: str, rel: str) -> bool:
        if not self._extra_includes:
            return False
        low = name.lower()
        rel_low = rel.replace("\\", "/").lower()
        for pat in self._extra_includes:
            if fnmatch.fnmatch(rel_low, pat) or fnmatch.fnmatch(low, pat):
                return True
        return False

    def _is_doc(self, name: str) -> bool:
        low = name.lower()
        return any(low.endswith(ext) for ext in self._doc_exts)

    def _has_marker(self, directory: Path) -> bool:
        try:
            entries = os.listdir(directory)
        except (PermissionError, OSError):
            return False
        low_entries = [e.lower() for e in entries]
        for marker in self._markers:
            if "*" in marker or "?" in marker:
                if any(fnmatch.fnmatch(e, marker) for e in low_entries):
                    return True
            elif marker in low_entries:
                return True
        return False

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def scan(self) -> ScanResult:
        result = ScanResult()
        seen_files: Set[str] = set()
        seen_projects: Set[str] = set()

        roots = self.cfg.expanded_scan_roots()
        if not roots:
            self.progress("没有可用的扫描根目录。")
            return result

        for root in roots:
            self.progress(f"扫描根目录: {root}")
            self._walk_root(root, result, seen_files, seen_projects)

        result.total_bytes = sum(
            (it.path.stat().st_size for it in result.files if it.path.exists()),
            0,
        )
        return result

    def _walk_root(
        self,
        root: Path,
        result: ScanResult,
        seen_files: Set[str],
        seen_projects: Set[str],
    ) -> None:
        stack: List[Path] = [root]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except (PermissionError, OSError):
                result.skipped_dirs += 1
                continue

            # 判断当前目录是否为项目根
            is_project_root = self._has_marker(current) and current != root
            if is_project_root:
                key = str(current.resolve())
                if key not in seen_projects:
                    seen_projects.add(key)
                    result.projects.append(current)
                    self.progress(f"  发现项目: {current}")
                self._collect_project(current, root, result, seen_files)
                continue  # 项目子树已整体处理，不再向下递归

            for entry in entries:
                try:
                    rel = os.path.relpath(entry.path, root)
                except ValueError:
                    rel = entry.name

                if entry.is_dir(follow_symlinks=self.cfg.follow_symlinks):
                    if self._is_excluded_dir(entry.name, rel) and not self._is_forced_include(
                        entry.name, rel
                    ):
                        result.skipped_dirs += 1
                        continue
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=self.cfg.follow_symlinks):
                    if self.cfg.include_docs and self.cfg.include_loose_docs and self._is_doc(
                        entry.name
                    ):
                        self._add_file(
                            Path(entry.path), "doc", root, None, result, seen_files, rel
                        )

    def _collect_project(
        self,
        project_root: Path,
        scan_root: Path,
        result: ScanResult,
        seen_files: Set[str],
    ) -> None:
        stack: List[Path] = [project_root]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except (PermissionError, OSError):
                result.skipped_dirs += 1
                continue
            for entry in entries:
                try:
                    rel = os.path.relpath(entry.path, scan_root)
                except ValueError:
                    rel = entry.name
                if entry.is_dir(follow_symlinks=self.cfg.follow_symlinks):
                    if self._is_excluded_dir(entry.name, rel) and not self._is_forced_include(
                        entry.name, rel
                    ):
                        result.skipped_dirs += 1
                        continue
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=self.cfg.follow_symlinks):
                    self._add_file(
                        Path(entry.path), "project", scan_root, project_root, result, seen_files, rel
                    )

    def _add_file(
        self,
        path: Path,
        kind: str,
        root: Path,
        project_root: Optional[Path],
        result: ScanResult,
        seen_files: Set[str],
        rel: str,
    ) -> None:
        if self._is_excluded_file(path.name, rel) and not self._is_forced_include(path.name, rel):
            result.skipped_files += 1
            return
        try:
            size = path.stat().st_size
        except OSError:
            result.skipped_files += 1
            return
        if self._max_bytes and size > self._max_bytes:
            result.skipped_files += 1
            return
        key = str(path.resolve())
        if key in seen_files:
            return
        seen_files.add(key)
        result.files.append(ScanItem(path=path, kind=kind, root=root, project_root=project_root))


def format_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"
