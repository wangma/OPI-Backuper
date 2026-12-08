"""V1.2 命令行入口：scan / pack / restore / config / gui / remind / scheduler / audit。"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

from . import __version__
from .audit import make_audit
from .config import Config, default_config_path
from .models import PackageType, Trigger, format_bytes
from .packer import Packer
from .restorer import Restorer
from .scanner import Scanner
from .scheduler import generate_files
from .space import SpaceMonitor

ProgressCb = Optional[object]


class Decision:
    """空间不足等待决策：可由界面线程或控制台线程设置。"""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.choice: Optional[str] = None

    def set(self, choice: str) -> None:
        self.choice = choice
        self.event.set()

    def wait(self, timeout: int) -> Optional[str]:
        self.event.wait(max(0, int(timeout)))
        return self.choice


def _load_config(args: argparse.Namespace) -> Config:
    path = Path(args.config).expanduser() if getattr(args, "config", None) else default_config_path()
    return Config.load(path)


def _validate_paths(cfg: Config) -> bool:
    try:
        cfg.validate_active_paths()
        return True
    except ValueError as exc:
        print(f"[路径错误] {exc}")
        return False


def _output_exclude(cfg: Config) -> list:
    home = Path.home().resolve()
    out = cfg.expanded_backup_root()
    try:
        rel = out.relative_to(home)
        return [str(rel).replace("\\", "/")]
    except ValueError:
        return []


def _console_decision(timeout: int, valid: Dict[str, str]) -> Optional[str]:
    decision = Decision()

    def reader() -> None:
        while not decision.event.is_set():
            try:
                line = sys.stdin.readline()
            except (OSError, ValueError):
                return
            if not line:
                return
            value = line.strip()
            if value in valid:
                decision.set(value)
                return

    threading.Thread(target=reader, daemon=True).start()
    return decision.wait(timeout)


# ---------------------------------------------------------------------------
def cmd_scan(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not _validate_paths(cfg):
        return 2
    scheme = cfg.get_active_scheme()
    audit = make_audit(cfg)
    cfg.expanded_backup_root().mkdir(parents=True, exist_ok=True)
    monitor = SpaceMonitor(cfg, cfg.expanded_backup_root(), progress=print, log=audit.log)
    scanner = Scanner(cfg, scheme, progress=print, additional_excludes=_output_exclude(cfg))
    result = scanner.scan()
    snap = monitor.snapshot(
        result.normal.bytes, result.degraded.bytes, "预扫描完成"
    )
    print(
        f"方案: {scheme.name} | 正常包 {result.normal.files} 个 / {format_bytes(result.normal.bytes)} | "
        f"降级包 {result.degraded.files} 个 / {format_bytes(result.degraded.bytes)}"
    )
    print(
        f"当前剩余 {format_bytes(snap.free_bytes)} | 预算 {format_bytes(snap.budget_bytes)} | "
        f"正常满足={snap.normal_ok} | 降级满足={snap.degraded_ok}"
    )
    if args.list:
        for item in result.entries:
            print(f"  [{item.kind.value}] {item.rel}  {format_bytes(item.size)}")
    if result.excluded:
        print(f"被排除条目（最多显示 20）: {', '.join(result.excluded[:20])}")
    if result.anomalies:
        print(f"异常项（最多显示 20）: {', '.join(result.anomalies[:20])}")
    return 0


def _insufficient_flow(
    cfg: Config,
    monitor: SpaceMonitor,
    result,
    audit,
    normal_estimate: int,
    degraded_estimate: int,
) -> tuple:
    timeout = cfg.space.decision_timeout_seconds
    print("\n[空间不足] 正常全量包预估超过空间预算。")
    print(f"  当前剩余: {format_bytes(monitor.query())}")
    print(f"  空间预算: {format_bytes(monitor.budget_bytes)}")
    print(f"  正常包预估: {format_bytes(normal_estimate)}")
    print(f"  降级包预估: {format_bytes(degraded_estimate)}")
    print(f"  缺口: {format_bytes(normal_estimate - monitor.budget_bytes)}")
    print("  降级包仅含项目源代码、技术文档和文件结构目录。")
    casual = "\n".join(
        [
            "请选择：1=立即降级备份  2=清理空间后重试  3=更换备份位置后重试  4=取消本次备份",
            f"请在 {timeout} 秒内输入；无有效响应将按降级包预估决定自动降级或放弃备份。",
        ]
    )
    print(casual)
    audit.log({"event": "space_insufficient_prompt", "timeout": timeout})
    valid = {"1": "degrade", "2": "retry", "3": "location", "4": "cancel"}
    choice = _console_decision(timeout, valid)
    if choice is None:
        if monitor.snapshot(degraded_estimate=degraded_estimate, note="超时前复核").degraded_ok:
            audit.log({"event": "timeout_auto_degrade"})
            return PackageType.DEGRADED, Trigger.TIMEOUT, "10 分钟无有效响应，自动降级"
        audit.log({"event": "abort_degraded_over_budget"})
        print("[空间不足] 降级包预估也超过预算，不再备份，可退出。")
        return None, Trigger.ABORT, "降级包预估也超过预算"
    audit.log({"event": "user_decision", "choice": choice})
    if choice == "degrade":
        if monitor.snapshot(degraded_estimate=degraded_estimate, note="降级前复核").degraded_ok:
            return PackageType.DEGRADED, Trigger.USER, "用户选择立即降级备份"
        print("[空间不足] 降级包预估也超过预算，不再备份。")
        return None, Trigger.ABORT, "降级包预估也超过预算"
    if choice == "cancel":
        return None, Trigger.ABORT, "用户取消本次备份"
    return "RETRY" if choice == "retry" else "LOCATION", Trigger.USER, choice


def cmd_pack(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not _validate_paths(cfg):
        return 2
    scheme = cfg.get_active_scheme()
    audit = make_audit(cfg)
    out = cfg.expanded_backup_root()
    out.mkdir(parents=True, exist_ok=True)
    monitor = SpaceMonitor(cfg, out, progress=print, log=audit.log)

    attempts = 0
    while attempts < 3:
        attempts += 1
        scanner = Scanner(cfg, scheme, progress=print, additional_excludes=_output_exclude(cfg))
        result = scanner.scan()
        snap = monitor.snapshot(
            result.normal.bytes, result.degraded.bytes, "预扫描完成"
        )
        if args.dry_run:
            print("（dry-run，不生成压缩包）")
            return 0
        if snap.normal_ok:
            package_type, trigger, reason = PackageType.NORMAL, Trigger.NORMAL, ""
        else:
            package_type, trigger, reason = _insufficient_flow(
                cfg, monitor, result, audit, result.normal.bytes, result.degraded.bytes
            )
            if package_type == "RETRY":
                continue
            if package_type == "LOCATION":
                print("[空间不足] 请通过 config/gui 修改备份根目录后重试。")
                return 2
            if package_type is None:
                print(f"[取消] {reason}")
                return 1

        recheck = monitor.snapshot(
            result.normal.bytes if package_type == PackageType.NORMAL else 0,
            result.degraded.bytes if package_type == PackageType.DEGRADED else 0,
            "备份前复核",
        )
        if package_type == PackageType.NORMAL and not recheck.normal_ok:
            package_type, trigger, reason = _insufficient_flow(
                cfg, monitor, result, audit, result.normal.bytes, result.degraded.bytes
            )
            if package_type not in (PackageType.NORMAL, PackageType.DEGRADED):
                print(f"[取消] 复核后不再备份: {reason}")
                return 1

        packer = Packer(
            cfg,
            scheme,
            result,
            monitor,
            package_type,
            trigger,
            progress=print,
            degraded_reason=reason,
        )
        report = packer.pack()
        audit.log(report.to_dict())
        print(
            f"输出: {report.archive_path} | 包类型: {report.package_type.value} | "
            f"大小: {format_bytes(report.archive_bytes)} | 内容 SHA-256: {report.archive_sha256 or '无'}"
        )
        if report.package_type == PackageType.INCOMPLETE:
            print("未完成包仅供人工查看和提取，不可用于正式恢复。")
            return 3
        return 0
    print("[空间不足] 重试次数已用完。")
    return 2


def cmd_restore(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    package = Path(args.package).expanduser().resolve()
    target = Path(args.target).expanduser().resolve()
    audit = make_audit(cfg)
    restorer = Restorer(cfg, package, target, conflict=args.conflict, progress=print)
    pre = restorer.precheck()
    print(f"包类型: {pre['meta'].package_type.value} | 冲突数: {pre['conflicts']}")
    for error in pre["errors"]:
        print(f"[预检错误] {error}")
    for notice in pre["notices"]:
        print(f"[缺失提示] {notice}")
    if not pre["ok"] and not args.dry_run:
        return 1
    for action in restorer.plan()[:50]:
        print(f"  [{action.action}] {action.rel} - {action.detail}")
    if not args.yes and not args.dry_run:
        answer = input("确认执行恢复？输入 yes 继续: ").strip().lower()
        if answer != "yes":
            print("已取消。")
            return 1
    report = restorer.execute(dry_run=args.dry_run)
    audit.log(report.to_dict())
    print(
        f"恢复结果: 成功 {report.restored} | 跳过 {report.skipped} | "
        f"覆盖 {report.overwritten} | 重命名 {report.renamed} | 失败 {len(report.failed)}"
    )
    print(report.self_install_hint)
    if report.failed:
        print(f"回滚已执行: {report.rollback_done}")
        return 3
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    path = Path(args.config).expanduser() if getattr(args, "config", None) else default_config_path()
    if args.init:
        Config().save(path)
        print(f"已生成 V2 默认配置: {path}")
        return 0
    cfg = Config.load(path)
    if args.migrate:
        cfg.save(path)
        print(f"已写入迁移后的 V2 配置: {path}")
        return 0
    if args.show:
        print(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2))
        print(f"\n配置文件: {path}")
        return 0
    print(f"配置文件: {path}（存在: {path.exists()}，版本: {cfg.version}）")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import run_gui

    run_gui(args.config)
    return 0


def cmd_remind(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    scheme = cfg.get_active_scheme()
    out = cfg.expanded_backup_root()
    out.mkdir(parents=True, exist_ok=True)
    monitor = SpaceMonitor(cfg, out, progress=print)
    scanner = Scanner(cfg, scheme, progress=print, additional_excludes=_output_exclude(cfg))
    result = scanner.scan()
    snap = monitor.snapshot(result.normal.bytes, result.degraded.bytes, "周四提醒实时预扫描")
    print(
        f"[提醒] 建议执行本周全量备份。方案={scheme.name}，"
        f"备份根目录={out}，剩余={format_bytes(snap.free_bytes)}，"
        f"预计备份大小={format_bytes(result.normal.bytes)}"
    )
    print("[提醒] 本提醒不会自动开始备份。用户确认后才进入备份流程。")
    return 0


def cmd_scheduler(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    target = Path(args.output).expanduser().resolve()
    files = generate_files(cfg, target)
    print("[调度] 已生成以下文件（未安装、未执行）:")
    for name, path in files.items():
        print(f"  {name}: {path}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    from .audit import make_audit as _make

    events = _make(cfg).read_events(args.limit)
    print(json.dumps(events, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opi-backuper",
        description="开发板项目本地全量备份与恢复管理工具（V1.2）",
    )
    parser.add_argument("--version", action="version", version=f"OPI-Backuper {__version__}")
    parser.add_argument("-c", "--config", help="配置文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="实时预扫描与空间估算")
    p_scan.add_argument("--list", action="store_true", help="列出所有待打包文件")
    p_scan.set_defaults(func=cmd_scan)

    p_pack = sub.add_parser("pack", help="执行备份")
    p_pack.add_argument("--dry-run", action="store_true", help="只扫描不写入")
    p_pack.set_defaults(func=cmd_pack)

    p_restore = sub.add_parser("restore", help="从本地备份包恢复")
    p_restore.add_argument("package", help="备份包路径")
    p_restore.add_argument("target", help="恢复目标目录")
    p_restore.add_argument(
        "--conflict",
        choices=["skip", "overwrite", "backup", "rename"],
        default="backup",
        help="冲突策略，默认覆盖前备份原文件",
    )
    p_restore.add_argument("--dry-run", action="store_true", help="只生成计划不落盘")
    p_restore.add_argument("--yes", action="store_true", help="跳过确认")
    p_restore.set_defaults(func=cmd_restore)

    p_cfg = sub.add_parser("config", help="查看或初始化配置")
    p_cfg.add_argument("--show", action="store_true")
    p_cfg.add_argument("--init", action="store_true")
    p_cfg.add_argument("--migrate", action="store_true", help="将当前配置迁移并保存为 V2")
    p_cfg.set_defaults(func=cmd_config)

    p_gui = sub.add_parser("gui", help="打开图形界面")
    p_gui.set_defaults(func=cmd_gui)

    p_remind = sub.add_parser("remind", help="周四提醒入口（供调度脚本调用）")
    p_remind.set_defaults(func=cmd_remind)

    p_sched = sub.add_parser("scheduler", help="生成 cron/systemd/Windows 调度脚本")
    p_sched.add_argument("--output", required=True, help="脚本输出目录")
    p_sched.set_defaults(func=cmd_scheduler)

    p_audit = sub.add_parser("audit", help="查看审计日志")
    p_audit.add_argument("--limit", type=int, default=50)
    p_audit.set_defaults(func=cmd_audit)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\n已取消。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
