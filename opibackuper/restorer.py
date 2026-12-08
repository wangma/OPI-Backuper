"""V1.2 恢复引擎：校验、预检、计划、相对路径恢复、冲突策略与回滚。"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .config import Config
from .models import PackageMeta, PackageType, RestoreAction, RestoreReport
from .packer import sha256_of_file

ProgressCb = Optional[Callable[[str], None]]

SELF_INSTALL_HINT = (
    "如恢复后本软件缺失，请在源码目录手动执行 pip install -e .；程序不会自动执行任何安装。"
)

CONFLICT_POLICIES = ("skip", "overwrite", "backup", "rename")


class InvalidPackage(RuntimeError):
    """包不可用于正式恢复。"""


class Restorer:
    def __init__(
        self,
        config: Config,
        package: Path,
        target_root: Path,
        conflict: str = "backup",
        progress: ProgressCb = None,
    ) -> None:
        self.cfg = config
        self.package = Path(package)
        self.target_root = Path(target_root)
        if conflict not in CONFLICT_POLICIES:
            conflict = "backup"
        self.conflict = conflict
        self.progress = progress or (lambda _m: None)
        self.meta: Optional[PackageMeta] = None

    # ------------------------------------------------------------------
    def _is_zip(self) -> bool:
        return self.package.name.lower().endswith(".zip")

    def read_manifest(self) -> PackageMeta:
        if ".incomplete" in self.package.name:
            raise InvalidPackage("不完整包不可用于正式恢复")
        manifest_bytes: Optional[bytes] = None
        if self._is_zip():
            with zipfile.ZipFile(self.package, "r") as zf:
                names = set(zf.namelist())
                if "MANIFEST.json" not in names:
                    raise InvalidPackage("包内缺少 MANIFEST.json")
                manifest_bytes = zf.read("MANIFEST.json")
        else:
            with tarfile.open(self.package, "r:gz") as tf:
                try:
                    member = tf.getmember("MANIFEST.json")
                except KeyError:
                    raise InvalidPackage("包内缺少 MANIFEST.json")
                fh = tf.extractfile(member)
                if fh is None:
                    raise InvalidPackage("无法读取 MANIFEST.json")
                manifest_bytes = fh.read()
        if not manifest_bytes:
            raise InvalidPackage("MANIFEST.json 为空")
        try:
            data = json.loads(manifest_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise InvalidPackage(f"MANIFEST.json 解析失败: {exc}")
        meta = PackageMeta.from_dict(data)
        if meta.package_type == PackageType.INCOMPLETE:
            raise InvalidPackage("清单标记该包为不完整包，不可用于正式恢复")
        self.meta = meta
        return meta

    def verify_archive(self) -> Tuple[bool, str]:
        sidecar = self.package.with_name(self.package.name + ".sha256")
        if not sidecar.exists():
            return False, "缺少整包 SHA-256 校验文件"
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return False, f"校验文件读取失败: {exc}"
        expected = str(data.get("sha256", ""))
        if not expected:
            return False, "校验文件无 sha256 字段"
        try:
            actual = sha256_of_file(self.package)
        except OSError as exc:
            return False, f"校验计算失败: {exc}"
        return actual.lower() == expected.lower(), f"expected={expected} actual={actual}"

    def precheck(self) -> Dict[str, object]:
        meta = self.read_manifest()
        ok_hash, hash_detail = self.verify_archive()
        errors: List[str] = []
        if not ok_hash:
            errors.append(f"整包校验失败: {hash_detail}")
        if not self.package.exists():
            errors.append("备份包不存在")
        target = self.target_root
        if target.exists() and not target.is_dir():
            errors.append("目标路径存在但不是目录")
        conflicts = 0
        for item in meta.file_hashes:
            candidate = target / item.rel
            if candidate.exists():
                conflicts += 1
        notices: List[str] = []
        if meta.package_type == PackageType.DEGRADED:
            notices.extend(
                [
                    "降级包不包含依赖库",
                    "降级包不包含安装包",
                    "降级包不包含软件版本记录",
                ]
            )
        return {
            "ok": not errors,
            "errors": errors,
            "meta": meta,
            "hash_detail": hash_detail,
            "conflicts": conflicts,
            "notices": notices,
        }

    def plan(self) -> List[RestoreAction]:
        meta = self.meta or self.read_manifest()
        actions: List[RestoreAction] = []
        for rel in meta.empty_dirs:
            actions.append(RestoreAction(rel=rel, action="mkdir", detail="重建空目录"))
        for item in meta.file_hashes:
            target = self.target_root / item.rel
            if not target.exists():
                actions.append(RestoreAction(rel=item.rel, action="create", detail="恢复文件"))
            elif self.conflict == "skip":
                actions.append(RestoreAction(rel=item.rel, action="skip", detail="目标已存在"))
            elif self.conflict == "rename":
                actions.append(RestoreAction(rel=item.rel, action="rename", detail="保留原文件"))
            elif self.conflict == "backup":
                actions.append(RestoreAction(rel=item.rel, action="backup", detail="覆盖前备份原文件"))
            else:
                actions.append(RestoreAction(rel=item.rel, action="overwrite", detail="覆盖目标文件"))
        return actions

    # ------------------------------------------------------------------
    def execute(self, dry_run: bool = False) -> RestoreReport:
        pre = self.precheck()
        meta = pre["meta"]
        assert isinstance(meta, PackageMeta)
        report = RestoreReport(
            package_path=self.package,
            package_type=meta.package_type,
            target_root=self.target_root,
            self_install_hint=SELF_INSTALL_HINT,
            missing_notice=list(pre["notices"]),
            conflicts=[a for a in self.plan() if a.action != "create"],
        )
        if dry_run:
            return report
        if not pre["ok"]:
            report.failed.extend([str(x) for x in pre["errors"]])
            return report

        self.target_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        rollback_dir = self.target_root / f".opi-restore-rollback-{stamp}"
        created: List[Path] = []
        backups: Dict[Path, Path] = {}

        try:
            for rel in meta.empty_dirs:
                (self.target_root / rel).mkdir(parents=True, exist_ok=True)

            for item in meta.file_hashes:
                target = self.target_root / item.rel
                if target.exists() and self.conflict == "skip":
                    report.skipped += 1
                    continue
                if target.exists() and self.conflict == "rename":
                    target = target.with_name(target.name + ".restored")
                    report.renamed += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() and self.conflict in ("backup", "overwrite"):
                    backup = rollback_dir / item.rel
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(target), str(backup))
                    backups[item.rel] = backup
                    report.overwritten += 1
                elif not target.exists():
                    created.append(target)

                digest = hashlib.sha256()
                if self._is_zip():
                    with zipfile.ZipFile(self.package, "r") as zf:
                        with zf.open(item.rel, "r") as src, target.open("wb") as dst:
                            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                                digest.update(chunk)
                                dst.write(chunk)
                else:
                    with tarfile.open(self.package, "r:gz") as tf:
                        member = tf.extractfile(item.rel)
                        if member is None:
                            raise OSError(f"包内缺少文件: {item.rel}")
                        with member as src, target.open("wb") as dst:
                            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                                digest.update(chunk)
                                dst.write(chunk)
                if item.sha256 and digest.hexdigest().lower() != item.sha256.lower():
                    raise OSError(f"逐文件校验失败: {item.rel}")
                report.restored += 1
                self.progress(f"[恢复] {item.rel}")
        except (OSError, zipfile.BadZipFile, tarfile.TarError, KeyError) as exc:
            report.failed.append(str(exc))
            for path in created:
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
            for rel, backup in backups.items():
                target = self.target_root / rel
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(backup), str(target))
                except OSError:
                    pass
            report.rollback_done = True
            self.progress(f"[恢复] 失败并回滚: {exc}")
        return report
