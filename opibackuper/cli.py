"""命令行入口。

用法示例
--------
    opi-backuper scan                 # 只扫描，预览将打包哪些内容
    opi-backuper pack                 # 扫描并打包
    opi-backuper pack --format tar.gz # 指定格式
    opi-backuper gui                  # 打开图形设置界面
    opi-backuper config --show        # 查看当前配置
    opi-backuper config --init        # 生成默认配置文件
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import Config, default_config_path
from .packer import Packer
from .scanner import Scanner, format_bytes


def _load_config(args: argparse.Namespace) -> Config:
    path = Path(args.config).expanduser() if args.config else default_config_path()
    cfg = Config.load(path)
    # 命令行覆盖
    if getattr(args, "format", None):
        cfg.archive_format = args.format
    if getattr(args, "output", None):
        cfg.output_dir = args.output
    if getattr(args, "root", None):
        cfg.scan_roots = args.root
    if getattr(args, "max_size", None) is not None:
        cfg.max_file_size_mb = args.max_size
    return cfg


def _print_scan(scan) -> None:
    print(f"发现项目 {len(scan.projects)} 个：")
    for p in scan.projects:
        print(f"  - {p}")
    print(
        f"待打包文件 {scan.file_count} 个，共 {format_bytes(scan.total_bytes)}；"
        f"跳过目录 {scan.skipped_dirs}，跳过文件 {scan.skipped_files}"
    )


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    scanner = Scanner(cfg, progress=print)
    scan = scanner.scan()
    _print_scan(scan)
    if args.list:
        for item in scan.files:
            print(f"  [{item.kind}] {item.path}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    scanner = Scanner(cfg, progress=print)
    scan = scanner.scan()
    _print_scan(scan)
    if scan.file_count == 0:
        print("没有可打包的文件，已退出。")
        return 1
    if args.dry_run:
        print("（dry-run，不生成压缩包）")
        return 0
    packer = Packer(cfg, progress=print)
    result = packer.pack(scan)
    print(f"压缩包: {result.archive_path}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    path = Path(args.config).expanduser() if args.config else default_config_path()
    if args.init:
        cfg = Config()
        cfg.save(path)
        print(f"已生成默认配置: {path}")
        return 0
    cfg = Config.load(path)
    if args.show:
        import json

        print(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2))
        print(f"\n配置文件: {path}")
        return 0
    print(f"配置文件: {path}（存在: {path.exists()}）")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import run_gui

    run_gui(args.config)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opi-backuper",
        description="一键打包系统内的项目与文档，生成精简备份压缩包。",
    )
    parser.add_argument("--version", action="version", version=f"OPI-Backuper {__version__}")
    parser.add_argument("-c", "--config", help="配置文件路径（默认 ~/.config/opi-backuper/config.json）")

    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="扫描并预览将打包的内容")
    p_scan.add_argument("--root", action="append", help="扫描根目录（可多次指定）")
    p_scan.add_argument("--max-size", type=int, help="单文件大小上限 MB（0 不限制）")
    p_scan.add_argument("--list", action="store_true", help="列出所有待打包文件")
    p_scan.set_defaults(func=cmd_scan)

    p_pack = sub.add_parser("pack", help="扫描并生成压缩包")
    p_pack.add_argument("--root", action="append", help="扫描根目录（可多次指定）")
    p_pack.add_argument("--output", help="输出目录")
    p_pack.add_argument("--format", choices=["zip", "tar.gz"], help="压缩格式")
    p_pack.add_argument("--max-size", type=int, help="单文件大小上限 MB（0 不限制）")
    p_pack.add_argument("--dry-run", action="store_true", help="只扫描不打包")
    p_pack.set_defaults(func=cmd_pack)

    p_cfg = sub.add_parser("config", help="查看或初始化配置")
    p_cfg.add_argument("--show", action="store_true", help="打印当前配置")
    p_cfg.add_argument("--init", action="store_true", help="生成默认配置文件")
    p_cfg.set_defaults(func=cmd_config)

    p_gui = sub.add_parser("gui", help="打开图形设置界面")
    p_gui.set_defaults(func=cmd_gui)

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
