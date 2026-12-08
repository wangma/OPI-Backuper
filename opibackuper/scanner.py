"""V1.2 预扫描：仅 ``~`` 下、按方案目录类型分类、相对路径、双估算。"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple

from .config import Config
from .models import Counts, DirType, ScanEntry, ScanResult
from .models import format_bytes as _format_bytes

ProgressCb = Optional[Callable[[str], None]]
format_bytes = _format_bytes

MAX_EXCLUDED = 500
MAX_ANOMALIES = 200


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class Scanner:
    def __init__(
        self,
        config: Config,
        scheme,
        progress: ProgressCb = None,
        additional_excludes: Optional[List[str]] = None,
    ) -> None:
        self.cfg = config
        self.scheme = scheme
        self.progress = progress or (lambda _m: None)
        self.home = Path.home().resolve()
        self.follow_symlinks = bool(config.follow_symlinks)
        self.exclude_home_dotfiles = bool(scheme.exclude_home_dotfiles)
        self.exclude_dirs = {str(x).lower() for x in scheme.exclude_dirs}
        self.exclude_files = [str(x).lower() for x in scheme.exclude_files]
        self.exclude_exts = [str(x).lower() for x in scheme.exclude_exts]
        self.extra_excludes = [str(x).lower().replace("\\", "/") for x in scheme.extra_excludes]
        self.extra_includes = [str(x).lower().replace("\\", "/") for x in scheme.extra_includes]
        if additional_excludes:
            self.extra_excludes.extend(str(x).lower().replace("\\", "/") for x in additional_excludes)
        self.max_bytes = int(config.max_file_size_mb) * 1024 * 1024 if config.max_file_size_mb > 0 else 0
        self.source_specs: List[Tuple[Path, DirType]] = []
        self._build_specs()

    # ------------------------------------------------------------------
    def _expand(self, value: str) -> Path:
        if value == "~":
            return self.home
        if value.startswith("~/"):
            return self.home / value[2:]
        return Path(os.path.expanduser(value))

    def _build_specs(self) -> None:
        for src in self.scheme.source_dirs:
            raw = self._expand(src.path).resolve()
            if not raw.exists():
                self.progress(f"[预扫描] 源目录不存在: {src.path}")
                self._anomaly(f"源目录不存在: {src.path}")
                continue
            if not _under(raw, self.home):
                self.progress(f"[预扫描] 源目录超出 ~，跳过: {src.path}")
                self._anomaly(f"源目录超出 ~: {src.path}")
                continue
            self.source_specs.append((raw, src.kind))
        if not self.source_specs:
            self.progress("[预扫描] 没有可用源目录。")

    def _anomaly(self, message: str) -> None:
        result = getattr(self, "_result", None)
        if result is not None and len(result.anomalies) < MAX_ANOMALIES:
            result.anomalies.append(message)

    def _type_for(self, path: Path) -> Optional[DirType]:
        best_path: Optional[Path] = None
        best_kind: Optional[DirType] = None
        for root, kind in self.source_specs:
            if path == root or _under(path, root):
                if best_path is None or len(str(root)) > len(str(best_path)):
                    best_path, best_kind = root, kind
        return best_kind

    @staticmethod
    def _rel_home(path: Path, home: Path) -> str:
        try:
            rel = path.resolve().relative_to(home)
            value = str(rel).replace("\\", "/")
            return "." if value in ("", ".") else value
        except (ValueError, OSError):
            return str(path).replace("\\", "/")

    def _match_globs(self, rel_low: str, name_low: str, patterns: List[str]) -> bool:
        for pattern in patterns:
            if fnmatch.fnmatch(rel_low, pattern) or fnmatch.fnmatch(name_low, pattern):
                return True
        return False

    def _excluded_dir(self, name: str, rel: str) -> bool:
        low = name.lower()
        rel_low = rel.lower()
        if self.exclude_home_dotfiles and "/" not in rel and name.startswith("."):
            return True
        if low in self.exclude_dirs:
            return True
        return self._match_globs(rel_low, low, self.extra_excludes)

    def _excluded_file(self, name: str, rel: str) -> bool:
        low = name.lower()
        rel_low = rel.lower()
        if self.exclude_home_dotfiles and "/" not in rel and name.startswith("."):
            return True
        for pattern in self.exclude_files:
            if fnmatch.fnmatch(low, pattern):
                return True
        for ext in self.exclude_exts:
            if low.endswith(ext):
                return True
        return self._match_globs(rel_low, low, self.extra_excludes)

    def _forced(self, name: str, rel: str) -> bool:
        return self._match_globs(rel.lower(), name.lower(), self.extra_includes)

    # ------------------------------------------------------------------
    def scan(self) -> ScanResult:
        result = ScanResult()
        self._result = result
        seen_dirs: Set[Path] = set()
        visited_rel: Set[str] = set()
        non_empty: Set[str] = set()

        for root, _kind in self.source_specs:
            if root.is_file():
                self._add_file(root, result, non_empty)
                continue
            stack: List[Path] = [root]
            while stack:
                current = stack.pop()
                resolved = current.resolve()
                if resolved in seen_dirs:
                    continue
                seen_dirs.add(resolved)
                rel_dir = self._rel_home(current, self.home)
                if rel_dir and rel_dir != ".":
                    visited_rel.add(rel_dir)
                try:
                    entries = list(os.scandir(str(current)))
                except (OSError, PermissionError) as exc:
                    self._anomaly(f"无法读取目录 {current}: {exc}")
                    continue
                for entry in entries:
                    name = entry.name
                    rel = os.path.relpath(entry.path, str(self.home)).replace("\\", "/")
                    try:
                        is_dir = entry.is_dir(follow_symlinks=self.follow_symlinks)
                        is_file = entry.is_file(follow_symlinks=self.follow_symlinks)
                        is_link = entry.is_symlink()
                    except OSError as exc:
                        self._anomaly(f"无法判断条目 {entry.path}: {exc}")
                        continue
                    if is_link and not self.follow_symlinks:
                        self._anomaly(f"跳过符号链接: {entry.path}")
                        continue
                    if is_dir:
                        if self._excluded_dir(name, rel) and not self._forced(name, rel):
                            self._record_excluded(result, rel)
                            continue
                        try:
                            resolved_child = Path(entry.path).resolve()
                        except OSError:
                            self._anomaly(f"无法解析路径: {entry.path}")
                            continue
                        if not _under(resolved_child, self.home):
                            self._anomaly(f"路径解析后超出 ~，跳过: {entry.path}")
                            continue
                        stack.append(Path(entry.path))
                    elif is_file:
                        self._add_file(Path(entry.path), result, non_empty, rel=rel)
                    else:
                        self._anomaly(f"跳过特殊条目: {entry.path}")

        result.empty_dirs = sorted(visited_rel - non_empty)
        self.progress(
            f"[预扫描] 正常包 {result.normal.files} 个文件 / {format_bytes(result.normal.bytes)}；"
            f"降级包 {result.degraded.files} 个文件 / {format_bytes(result.degraded.bytes)}"
        )
        return result

    def _add_file(
        self,
        path: Path,
        result: ScanResult,
        non_empty: Set[str],
        rel: Optional[str] = None,
    ) -> None:
        name = path.name
        if rel is None:
            rel = os.path.relpath(str(path), str(self.home)).replace("\\", "/")
        if self._excluded_file(name, rel) and not self._forced(name, rel):
            self._record_excluded(result, rel)
            return
        try:
            resolved = path.resolve()
        except OSError:
            self._anomaly(f"无法解析文件: {path}")
            return
        if not _under(resolved, self.home):
            self._anomaly(f"文件解析后超出 ~，跳过: {path}")
            return
        try:
            size = path.stat().st_size
        except OSError as exc:
            self._anomaly(f"无法读取文件大小 {path}: {exc}")
            return
        if self.max_bytes and size > self.max_bytes:
            self._record_excluded(result, rel)
            return
        kind = self._type_for(resolved)
        if kind is None:
            self._record_excluded(result, rel)
            return
        rel_home = self._rel_home(path, self.home)
        result.entries.append(ScanEntry(path=path, rel=rel_home, kind=kind, size=size))
        result.normal.add(size)
        if kind.in_degraded:
            result.degraded.add(size)
        parts = rel_home.split("/")
        for i in range(1, len(parts)):
            non_empty.add("/".join(parts[:i]))

    def _record_excluded(self, result: ScanResult, rel: str) -> None:
        if len(result.excluded) < MAX_EXCLUDED:
            result.excluded.append(rel)
