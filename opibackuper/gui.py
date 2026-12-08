"""V1.2 图形界面：9 个页面，后台线程执行扫描/打包/恢复。"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Dict, List, Optional

from tkinter import filedialog, messagebox, simpledialog, ttk

from .audit import make_audit
from .config import Config, default_config_path
from .models import DirType, PackageType, SourceDir, Trigger, format_bytes
from .packer import Packer
from .restorer import Restorer, SELF_INSTALL_HINT
from .scanner import Scanner
from .scheduler import generate_files
from .space import SpaceMonitor

TAB_NAMES = [
    "仪表盘", "备份方案", "排除规则", "周四提醒",
    "备份执行", "备份包管理", "一键恢复", "软件与安装包", "日志",
]


def _split_lines(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _join_lines(items: List[str]) -> str:
    return "\n".join(items)


class SpaceDecisionDialog(tk.Toplevel):
    def __init__(self, parent, info: str, timeout: int, degraded_ok: bool) -> None:
        super().__init__(parent)
        self.title("空间不足决策")
        self.geometry("560x320")
        self.transient(parent)
        self.grab_set()
        self.result: Optional[str] = None
        self._deadline = time.time() + max(1, int(timeout))

        tk.Label(self, text="空间不足", font=("TkDefaultFont", 14, "bold")).pack(pady=(12, 4))
        tk.Label(self, text=info, justify="left", wraplength=520).pack(padx=12, pady=6)
        if not degraded_ok:
            tk.Label(
                self,
                text="降级包预估也超过空间预算：不会自动备份，倒计时结束后可退出。",
                foreground="#b00",
                wraplength=520,
            ).pack(padx=12, pady=4)
        self.lbl_countdown = tk.Label(self, text="", foreground="#b00")
        self.lbl_countdown.pack(pady=4)

        bar = ttk.Frame(self)
        bar.pack(pady=10)
        if degraded_ok:
            ttk.Button(bar, text="立即降级备份", command=lambda: self._choose("degrade")).pack(side="left", padx=4)
        ttk.Button(bar, text="清理空间后重试", command=lambda: self._choose("retry")).pack(side="left", padx=4)
        ttk.Button(bar, text="更换备份位置后重试", command=lambda: self._choose("location")).pack(side="left", padx=4)
        ttk.Button(bar, text="取消本次备份", command=lambda: self._choose("cancel")).pack(side="left", padx=4)

        self.protocol("WM_DELETE_WINDOW", lambda: None)
        self.after(200, self._tick)

    def _tick(self) -> None:
        remaining = int(self._deadline - time.time())
        if remaining <= 0:
            self._choose("timeout")
            return
        self.lbl_countdown.configure(text=f"剩余 {remaining} 秒；无有效响应将按降级包预估决定。")
        self.after(200, self._tick)

    def _choose(self, value: str) -> None:
        if self.result is None:
            self.result = value
        self.grab_release()
        self.destroy()


class BackuperApp(tk.Tk):
    def __init__(self, config_path: Optional[str] = None) -> None:
        super().__init__()
        self.title("OPI-Backuper — 开发板本地全量备份与恢复")
        self.geometry("980x760")
        self.minsize(860, 620)
        self.config_path = Path(config_path).expanduser() if config_path else default_config_path()
        self.cfg = Config.load(self.config_path)
        self._logs: "queue.Queue[str]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._last_report = None
        self._scan_result = None
        self._scan_signature = None

        self._build_ui()
        self._load_into_ui()
        self.after(100, self._drain_log)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tabs = {}
        for name in TAB_NAMES:
            frame = ttk.Frame(self.nb)
            self.nb.add(frame, text=name)
            self.tabs[name] = frame

        self._build_dashboard(self.tabs["仪表盘"])
        self._build_schemes(self.tabs["备份方案"])
        self._build_rules(self.tabs["排除规则"])
        self._build_reminder(self.tabs["周四提醒"])
        self._build_run(self.tabs["备份执行"])
        self._build_packages(self.tabs["备份包管理"])
        self._build_restore(self.tabs["一键恢复"])
        self._build_software(self.tabs["软件与安装包"])
        self._build_logs(self.tabs["日志"])

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="保存配置", command=self._save_config).pack(side="left")
        ttk.Button(bar, text="恢复默认", command=self._reset_defaults).pack(side="left", padx=6)
        ttk.Label(bar, text=f"配置: {self.config_path}", foreground="#666").pack(side="right")

    def _build_dashboard(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        lf = ttk.LabelFrame(parent, text="状态概览")
        lf.pack(fill="x", **pad)
        self.lbl_next_reminder = ttk.Label(lf, text="下次提醒: 周四 23:00")
        self.lbl_next_reminder.pack(anchor="w", padx=8, pady=4)
        self.lbl_last_backup = ttk.Label(lf, text="上次备份: 尚无记录")
        self.lbl_last_backup.pack(anchor="w", padx=8, pady=4)
        self.lbl_root = ttk.Label(lf, text="备份输出目录: -")
        self.lbl_root.pack(anchor="w", padx=8, pady=4)
        self.lbl_space = ttk.Label(lf, text="当前剩余 / 预算: -")
        self.lbl_space.pack(anchor="w", padx=8, pady=4)
        self.lbl_estimate = ttk.Label(lf, text="实时预计备份大小: 未扫描")
        self.lbl_estimate.pack(anchor="w", padx=8, pady=4)
        box = ttk.Frame(parent)
        box.pack(fill="x", **pad)
        ttk.Button(box, text="前往备份执行", command=lambda: self._switch_run("pack")).pack(side="left", padx=4)
        ttk.Button(box, text="一键恢复", command=lambda: self.nb.select(self.tabs["一键恢复"])).pack(side="left", padx=4)
        ttk.Button(box, text="刷新状态", command=self._refresh_dashboard).pack(side="left", padx=4)

    def _build_schemes(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        lf = ttk.LabelFrame(parent, text="备份方案（目录类型决定降级包范围）")
        lf.pack(fill="both", expand=True, **pad)
        self.lst_schemes = tk.Listbox(lf, height=8)
        self.lst_schemes.pack(side="left", fill="y", padx=6, pady=6)
        self.lst_schemes.bind("<<ListboxSelect>>", lambda _e: self._load_scheme_into_ui())
        right = ttk.Frame(lf)
        right.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        ttk.Label(
            right,
            text="方案只管理排除规则和归档选项；备份源目录与目录类型请在“备份执行”页选择。",
            foreground="#666",
        ).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.var_include_version = tk.BooleanVar(value=True)
        self.var_include_env = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="记录软件版本", variable=self.var_include_version).pack(side="left")
        ttk.Checkbutton(row, text="记录环境键名", variable=self.var_include_env).pack(side="left", padx=8)
        ttk.Label(right, text="包名前缀:").pack(anchor="w", pady=(6, 0))
        self.var_prefix = tk.StringVar(value="opi-backup")
        ttk.Entry(right, textvariable=self.var_prefix).pack(fill="x")
        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="应用修改", command=self._apply_scheme).pack(side="left")
        ttk.Button(bar, text="新增方案", command=self._add_scheme).pack(side="left", padx=6)
        ttk.Button(bar, text="复制方案", command=self._copy_scheme).pack(side="left")
        ttk.Button(bar, text="删除方案", command=self._delete_scheme).pack(side="left", padx=6)

    def _build_rules(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        grid = ttk.Frame(parent)
        grid.pack(fill="both", expand=True, **pad)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        self.txt_ex_dirs = self._make_box(grid, 0, 0, "排除目录名")
        self.txt_ex_files = self._make_box(grid, 0, 1, "排除文件名模式")
        self.txt_ex_exts = self._make_box(grid, 1, 0, "排除扩展名")
        self.txt_ex_glob = self._make_box(grid, 1, 1, "额外排除（glob，相对 ~）")
        self.txt_in_glob = self._make_box(grid, 2, 0, "强制包含（glob，优先于排除）")
        ttk.Button(parent, text="应用到当前方案", command=self._apply_rules).pack(pady=6)
        ttk.Label(parent, text="强制包含只覆盖排除规则，不改变目录类型。", foreground="#666").pack()

    def _make_box(self, grid, row, col, title):
        lf = ttk.LabelFrame(grid, text=title)
        lf.grid(row=row, column=col, sticky="nsew", padx=4, pady=4)
        txt = tk.Text(lf, height=8, wrap="none")
        txt.pack(fill="both", expand=True, padx=4, pady=4)
        return txt

    def _build_reminder(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        lf = ttk.LabelFrame(parent, text="周四晚提醒")
        lf.pack(fill="x", **pad)
        self.var_remind_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(lf, text="启用提醒", variable=self.var_remind_enabled).pack(anchor="w", padx=8, pady=4)
        row = ttk.Frame(lf)
        row.pack(fill="x", padx=8, pady=4)
        ttk.Label(row, text="星期（4=周四）:").pack(side="left")
        self.var_weekday = tk.IntVar(value=4)
        ttk.Spinbox(row, from_=0, to=6, textvariable=self.var_weekday, width=5).pack(side="left", padx=6)
        ttk.Label(row, text="时间:").pack(side="left")
        self.var_remind_time = tk.StringVar(value="23:00")
        ttk.Entry(row, textvariable=self.var_remind_time, width=10).pack(side="left", padx=6)
        ttk.Label(lf, text="到点只启动程序并提示，不自动开始备份。", foreground="#666").pack(anchor="w", padx=8, pady=4)
        ttk.Button(parent, text="生成调度脚本（不安装）", command=self._generate_scheduler).pack(pady=6)

    def _build_run(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        self.var_backup_root = tk.StringVar()
        self.var_run_source = tk.StringVar()
        self.var_run_source_kind = tk.StringVar(value=DirType.PROJECT_SOURCE.value)

        setup = ttk.LabelFrame(parent, text="本次备份设置")
        setup.pack(fill="x", **pad)
        src_row = ttk.Frame(setup)
        src_row.pack(fill="x", padx=6, pady=(6, 4))
        ttk.Label(src_row, text="备份源目录:").pack(side="left")
        ttk.Entry(src_row, textvariable=self.var_run_source).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(src_row, text="重新选择…", command=self._pick_run_source).pack(side="left")

        src_bar = ttk.Frame(setup)
        src_bar.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(src_bar, text="目录类型:").pack(side="left")
        ttk.Combobox(
            src_bar,
            textvariable=self.var_run_source_kind,
            values=[kind.value for kind in DirType],
            state="readonly",
            width=18,
        ).pack(side="left", padx=4)
        ttk.Button(src_bar, text="加载上次", command=self._load_last_run_source).pack(side="left", padx=6)
        ttk.Label(
            setup,
            text="每次只备份 1 个源目录；启动后自动加载上次选择，也可重新选择或点击“加载上次”。",
            foreground="#666",
        ).pack(fill="x", padx=6, pady=(0, 4))

        out_row = ttk.Frame(setup)
        out_row.pack(fill="x", padx=6, pady=6)
        ttk.Label(out_row, text="备份输出目录:").pack(side="left")
        ttk.Entry(out_row, textvariable=self.var_backup_root).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(out_row, text="浏览…", command=self._pick_backup_root).pack(side="left")
        ttk.Button(out_row, text="打开输出目录", command=self._open_output).pack(side="left", padx=6)
        ttk.Label(
            setup,
            text="源目录与输出目录不得重叠；预扫描日志会显示本次源目录和输出目录。",
            foreground="#666",
        ).pack(fill="x", padx=6, pady=(0, 6))

        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        self.btn_scan = ttk.Button(bar, text="实时预扫描", command=self._do_scan)
        self.btn_scan.pack(side="left")
        self.btn_pack = ttk.Button(bar, text="确认并开始备份", command=self._do_pack)
        self.btn_pack.pack(side="left", padx=6)

        self.progress = ttk.Progressbar(parent, mode="determinate", maximum=100)
        self.progress.pack(fill="x", **pad)
        self.lbl_run_summary = ttk.Label(parent, text="尚未预扫描；请先点击“实时预扫描”。")
        self.lbl_run_summary.pack(fill="x", padx=8)
        lf = ttk.LabelFrame(parent, text="日志")
        lf.pack(fill="both", expand=True, **pad)
        self.txt_log = tk.Text(lf, height=14, wrap="word", state="disabled")
        self.txt_log.pack(fill="both", expand=True, side="left", padx=(4, 0), pady=4)
        sb = ttk.Scrollbar(lf, command=self.txt_log.yview)
        sb.pack(side="right", fill="y", pady=4)
        self.txt_log.configure(yscrollcommand=sb.set)

    def _build_packages(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        lf = ttk.LabelFrame(parent, text="备份包列表")
        lf.pack(fill="both", expand=True, **pad)
        self.lst_packages = tk.Listbox(lf)
        self.lst_packages.pack(side="left", fill="y", padx=6, pady=6)
        self.txt_package_detail = tk.Text(lf, wrap="word", state="disabled")
        self.txt_package_detail.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        self.lst_packages.bind("<<ListboxSelect>>", lambda _e: _placeholder())
        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="刷新", command=self._refresh_packages).pack(side="left")
        ttk.Button(bar, text="打开所在目录", command=self._open_output).pack(side="left", padx=6)
        ttk.Label(parent, text="上传百度网盘请手动完成；软件不上传、不下载。", foreground="#666").pack()

    def _build_restore(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        lf = ttk.LabelFrame(parent, text="本地导入备份包")
        lf.pack(fill="x", **pad)
        self.var_package = tk.StringVar()
        self.var_target = tk.StringVar()
        self.var_import_root = tk.StringVar()
        self.var_conflict = tk.StringVar(value="backup")
        for label, var, cmd in (
            ("备份包来源目录", self.var_import_root, self._pick_import_root),
            ("备份包", self.var_package, self._pick_package),
            ("目标目录", self.var_target, self._pick_target),
        ):
            row = ttk.Frame(lf)
            row.pack(fill="x", padx=6, pady=6)
            ttk.Label(row, text=label, width=12).pack(side="left")
            ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True, padx=4)
            ttk.Button(row, text="选择…", command=cmd).pack(side="left")
        row = ttk.Frame(lf)
        row.pack(fill="x", padx=6, pady=6)
        ttk.Label(row, text="冲突策略:").pack(side="left")
        ttk.Combobox(
            row,
            textvariable=self.var_conflict,
            values=["backup", "skip", "overwrite", "rename"],
            state="readonly",
            width=14,
        ).pack(side="left", padx=6)
        ttk.Label(
            lf,
            text="备份包来源目录用于记住你从网盘手动下载备份包后保存的位置；也可用“备份包”一行临时选择任意文件。",
            foreground="#666",
        ).pack(fill="x", padx=6, pady=(0, 6))
        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="预检与计划", command=self._do_restore_precheck).pack(side="left")
        ttk.Button(bar, text="执行恢复", command=self._do_restore).pack(side="left", padx=6)
        self.txt_restore = tk.Text(parent, height=16, wrap="word", state="disabled")
        self.txt_restore.pack(fill="both", expand=True, **pad)
        ttk.Label(parent, text=SELF_INSTALL_HINT, foreground="#666", wraplength=760).pack()

    def _build_software(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        ttk.Label(parent, text="软件版本与安装包索引仅供人工参考；程序不执行第三方软件安装。", foreground="#666").pack(anchor="w", **pad)
        self.txt_software = tk.Text(parent, wrap="word", state="disabled")
        self.txt_software.pack(fill="both", expand=True, **pad)
        self._set_text(self.txt_software, SELF_INSTALL_HINT)

    def _build_logs(self, parent) -> None:
        pad = {"padx": 8, "pady": 6}
        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="刷新", command=self._refresh_logs).pack(side="left")
        ttk.Button(bar, text="导出报告", command=self._export_report).pack(side="left", padx=6)
        self.txt_audit = tk.Text(parent, wrap="word", state="disabled")
        self.txt_audit.pack(fill="both", expand=True, **pad)

    # ------------------------------------------------------------------
    def _set_text(self, widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def _load_into_ui(self) -> None:
        cfg = self.cfg
        session = cfg.session
        if session.get("active_scheme") and any(s.name == session["active_scheme"] for s in cfg.schemes):
            cfg.active_scheme = session["active_scheme"]
        last_source = self._last_run_source()
        if session.get("source_dirs"):
            scheme = cfg.get_active_scheme()
            scheme.source_dirs = [last_source] if last_source else []
        if session.get("backup_root"):
            cfg.backup_root = str(session["backup_root"])
        if session.get("import_root"):
            cfg.import_root = str(session["import_root"])
        if session.get("archive_format") in ("zip", "tar.gz"):
            cfg.archive_format = str(session["archive_format"])
        if last_source:
            self.var_run_source.set(last_source.path)
            self.var_run_source_kind.set(last_source.kind.value)
        self.var_backup_root.set(cfg.backup_root)
        self.var_import_root.set(cfg.import_root)
        self.var_remind_enabled.set(cfg.reminder.enabled)
        self.var_weekday.set(cfg.reminder.weekday)
        self.var_remind_time.set(cfg.reminder.time)
        if session.get("restore_target"):
            self.var_target.set(str(session["restore_target"]))
        if session.get("conflict") in ("skip", "overwrite", "backup", "rename"):
            self.var_conflict.set(str(session["conflict"]))
        self.lst_schemes.delete(0, "end")
        for scheme in cfg.schemes:
            self.lst_schemes.insert("end", scheme.name)
        if cfg.schemes:
            selected = 0
            for idx, scheme in enumerate(cfg.schemes):
                if scheme.name == cfg.active_scheme:
                    selected = idx
                    break
            self.lst_schemes.selection_set(selected)
            self._load_scheme_into_ui()
        self._load_rules_into_ui()
        self._refresh_dashboard()
        self._refresh_packages()
        self._refresh_logs()

    def _last_run_source(self) -> Optional[SourceDir]:
        items = self.cfg.session.get("source_dirs") or []
        for item in items:
            if isinstance(item, dict):
                return SourceDir.from_dict(item)
        scheme = self.cfg.get_active_scheme()
        return scheme.source_dirs[0] if scheme.source_dirs else None

    def _load_last_run_source(self) -> None:
        last = self._last_run_source()
        if not last:
            messagebox.showinfo("加载上次", "尚无上次选择的备份源目录，请先重新选择。")
            return
        self.var_run_source.set(last.path)
        self.var_run_source_kind.set(last.kind.value)

    def _parsed_run_sources(self) -> List[SourceDir]:
        path = self.var_run_source.get().strip()
        if not path:
            return []
        kind = self.var_run_source_kind.get().strip().lower()
        try:
            dtype = DirType(kind)
        except ValueError:
            dtype = DirType.PROJECT_SOURCE
        return [SourceDir(path=path, kind=dtype)]

    def _pick_run_source(self) -> None:
        directory = filedialog.askdirectory(title="选择备份源目录")
        if directory:
            self.var_run_source.set(directory)

    def _load_scheme_into_ui(self) -> None:
        scheme = self._selected_scheme()
        self.cfg.active_scheme = scheme.name
        self.var_include_version.set(scheme.include_version)
        self.var_include_env.set(scheme.include_env_summary)
        self.var_prefix.set(scheme.archive_prefix)
        self._load_rules_into_ui()

    def _load_rules_into_ui(self) -> None:
        scheme = self.cfg.get_active_scheme()
        self.txt_ex_dirs.delete("1.0", "end")
        self.txt_ex_dirs.insert("1.0", _join_lines(scheme.exclude_dirs))
        self.txt_ex_files.delete("1.0", "end")
        self.txt_ex_files.insert("1.0", _join_lines(scheme.exclude_files))
        self.txt_ex_exts.delete("1.0", "end")
        self.txt_ex_exts.insert("1.0", _join_lines(scheme.exclude_exts))
        self.txt_ex_glob.delete("1.0", "end")
        self.txt_ex_glob.insert("1.0", _join_lines(scheme.extra_excludes))
        self.txt_in_glob.delete("1.0", "end")
        self.txt_in_glob.insert("1.0", _join_lines(scheme.extra_includes))

    def _selected_scheme(self):
        selection = self.lst_schemes.curselection()
        if not selection:
            return self.cfg.get_active_scheme()
        name = self.lst_schemes.get(selection[0])
        for scheme in self.cfg.schemes:
            if scheme.name == name:
                return scheme
        return self.cfg.get_active_scheme()

    # ------------------------------------------------------------------
    def _apply_scheme(self) -> None:
        scheme = self._selected_scheme()
        scheme.include_version = bool(self.var_include_version.get())
        scheme.include_env_summary = bool(self.var_include_env.get())
        scheme.archive_prefix = self.var_prefix.get().strip() or "opi-backup"
        self.cfg.active_scheme = scheme.name
        self._log(f"已应用方案修改: {scheme.name}")

    def _apply_rules(self) -> None:
        scheme = self._selected_scheme()
        scheme.exclude_dirs = _split_lines(self.txt_ex_dirs.get("1.0", "end"))
        scheme.exclude_files = _split_lines(self.txt_ex_files.get("1.0", "end"))
        scheme.exclude_exts = _split_lines(self.txt_ex_exts.get("1.0", "end"))
        scheme.extra_excludes = _split_lines(self.txt_ex_glob.get("1.0", "end"))
        scheme.extra_includes = _split_lines(self.txt_in_glob.get("1.0", "end"))
        self._log(f"已应用排除规则: {scheme.name}")

    def _add_scheme(self) -> None:
        name = simpledialog.askstring("新增方案", "方案名称:")
        if not name:
            return
        from .models import Scheme

        scheme = Scheme(name=name)
        self.cfg.schemes.append(scheme)
        self.cfg.active_scheme = name
        self.lst_schemes.insert("end", name)
        self.lst_schemes.selection_clear(0, "end")
        self.lst_schemes.selection_set("end")
        self._load_scheme_into_ui()

    def _copy_scheme(self) -> None:
        import copy

        scheme = copy.deepcopy(self._selected_scheme())
        scheme.name = scheme.name + " 副本"
        scheme.is_default = False
        self.cfg.schemes.append(scheme)
        self.cfg.active_scheme = scheme.name
        self.lst_schemes.insert("end", scheme.name)
        self.lst_schemes.selection_clear(0, "end")
        self.lst_schemes.selection_set("end")
        self._load_scheme_into_ui()

    def _delete_scheme(self) -> None:
        if len(self.cfg.schemes) <= 1:
            messagebox.showinfo("提示", "至少保留一个方案。")
            return
        scheme = self._selected_scheme()
        if not messagebox.askyesno("删除方案", f"确定删除“{scheme.name}”？"):
            return
        self.cfg.schemes = [s for s in self.cfg.schemes if s.name != scheme.name]
        self.cfg.active_scheme = self.cfg.schemes[0].name
        self.lst_schemes.delete(0, "end")
        for s in self.cfg.schemes:
            self.lst_schemes.insert("end", s.name)
        self.lst_schemes.selection_set(0)
        self._load_scheme_into_ui()

    def _collect_session(self) -> None:
        cfg = self.cfg
        scheme = self._selected_scheme()
        scheme.source_dirs = self._parsed_run_sources()
        cfg.active_scheme = scheme.name
        cfg.session = {
            "active_scheme": scheme.name,
            "source_dirs": [d.to_dict() for d in scheme.source_dirs],
            "backup_root": cfg.backup_root,
            "import_root": cfg.import_root,
            "restore_target": self.var_target.get().strip(),
            "conflict": self.var_conflict.get(),
            "archive_format": cfg.archive_format,
        }

    def _save_config(self) -> bool:
        cfg = self.cfg
        cfg.backup_root = self.var_backup_root.get().strip() or "~/opi-backups"
        cfg.import_root = self.var_import_root.get().strip() or cfg.backup_root
        cfg.reminder.enabled = bool(self.var_remind_enabled.get())
        try:
            cfg.reminder.weekday = int(self.var_weekday.get())
        except (ValueError, tk.TclError):
            cfg.reminder.weekday = 4
        cfg.reminder.time = self.var_remind_time.get().strip() or "23:00"
        self._collect_session()
        try:
            cfg.validate_active_paths()
        except ValueError as exc:
            messagebox.showerror("路径冲突", str(exc))
            return False
        cfg.save(self.config_path)
        self._log(f"配置已保存（含上次选择）: {self.config_path}")
        return True

    def _on_close(self) -> None:
        try:
            self._save_config()
        finally:
            self.destroy()

    def _reset_defaults(self) -> None:
        if messagebox.askyesno("恢复默认", "确定恢复所有设置为默认值？"):
            self.cfg = Config()
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self._load_into_ui()
            self._log("已恢复默认（尚未保存）。")

    def _pick_backup_root(self) -> None:
        d = filedialog.askdirectory(title="选择备份输出目录")
        if d:
            self.var_backup_root.set(d)

    def _pick_import_root(self) -> None:
        d = filedialog.askdirectory(title="选择备份包来源目录")
        if d:
            self.var_import_root.set(d)

    def _pick_package(self) -> None:
        initial = Path(self.var_import_root.get()).expanduser()
        f = filedialog.askopenfilename(title="选择备份包", initialdir=str(initial))
        if f:
            self.var_package.set(f)

    def _pick_target(self) -> None:
        d = filedialog.askdirectory(title="选择恢复目标目录")
        if d:
            self.var_target.set(d)

    def _open_output(self) -> None:
        out = Path(self.var_backup_root.get()).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(out))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(out)])
            else:
                subprocess.Popen(["xdg-open", str(out)])
        except OSError as exc:
            messagebox.showerror("打开失败", str(exc))

    def _generate_scheduler(self) -> None:
        out = filedialog.askdirectory(title="选择调度脚本输出目录")
        if not out:
            return
        files = generate_files(self.cfg, Path(out))
        self._log(f"调度脚本已生成（未安装）: {out}，共 {len(files)} 个文件")

    # ------------------------------------------------------------------
    def _busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.btn_scan.configure(state=state)
        self.btn_pack.configure(state=state)

    def _log(self, message: str) -> None:
        self._logs.put(message)

    def _validate_run_selection(self) -> bool:
        sources = self._parsed_run_sources()
        if not sources:
            messagebox.showerror("参数错误", "请指定一个备份源目录。")
            return False
        source_path = Path(sources[0].path).expanduser()
        if not source_path.is_dir():
            messagebox.showerror("参数错误", f"备份源目录不存在或不是目录: {source_path}")
            return False
        return True

    def _log_backup_selection(self, action: str) -> None:
        sources = self._parsed_run_sources()
        out = self.cfg.expanded_backup_root()
        out_text = str(out)
        if self.cfg.backup_root != out_text:
            out_text = f"{self.cfg.backup_root} -> {out_text}"
        self._log(f"[{action}] 本次备份源目录（{len(sources)} 项）:")
        for idx, src in enumerate(sources, 1):
            src_text = str(Path(src.path).expanduser())
            if src.path != src_text:
                src_text = f"{src.path} -> {src_text}"
            self._log(f"  {idx}. {src_text} | {src.kind.value}")
        self._log(f"[{action}] 备份输出目录: {out_text}")

    def _drain_log(self) -> None:
        try:
            while True:
                message = self._logs.get_nowait()
                self.txt_log.configure(state="normal")
                self.txt_log.insert("end", message + "\n")
                self.txt_log.see("end")
                self.txt_log.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain_log)

    def _summary(self, text: str) -> None:
        self.after(0, lambda: self.lbl_run_summary.configure(text=text))

    def _percent(self, value: float) -> None:
        self.after(0, lambda: self.progress.configure(value=value))

    def _ask_decision(self, info: str, timeout: int, degraded_ok: bool) -> Optional[str]:
        event = threading.Event()
        holder: Dict[str, Optional[str]] = {"result": None}

        def show() -> None:
            dialog = SpaceDecisionDialog(self, info, timeout, degraded_ok)
            self.wait_window(dialog)
            holder["result"] = dialog.result
            event.set()

        self.after(0, show)
        event.wait(max(1, timeout) + 5)
        return holder["result"]

    def _worker_run(self, fn) -> None:
        if self._worker and self._worker.is_alive():
            messagebox.showinfo("忙碌", "已有任务正在执行。")
            return
        self._busy(True)
        self.progress.configure(value=0)

        def wrapped():
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                self._log(f"任务出错: {exc}")
            finally:
                self.after(0, lambda: self._busy(False))

        self._worker = threading.Thread(target=wrapped, daemon=True)
        self._worker.start()

    def _current_scan_signature(self):
        cfg = self.cfg
        scheme = cfg.get_active_scheme()
        return (
            tuple((d.path, d.kind.value) for d in self._parsed_run_sources()),
            cfg.backup_root,
            cfg.archive_format,
            cfg.compression_level,
            scheme.name,
            tuple(scheme.exclude_dirs),
            tuple(scheme.exclude_files),
            tuple(scheme.exclude_exts),
            tuple(scheme.extra_excludes),
            tuple(scheme.extra_includes),
            bool(scheme.exclude_home_dotfiles),
        )

    def _do_scan(self) -> None:
        if not self._validate_run_selection() or not self._save_config():
            return
        self._scan_result = None
        self._scan_signature = self._current_scan_signature()
        self._log_backup_selection("预扫描")
        self._summary("正在预扫描，请稍候…")

        def work() -> None:
            cfg = self.cfg
            scheme = cfg.get_active_scheme()
            out = cfg.expanded_backup_root()
            out.mkdir(parents=True, exist_ok=True)
            monitor = SpaceMonitor(cfg, out, progress=self._log, log=make_audit(cfg).log)
            scanner = Scanner(cfg, scheme, progress=self._log)
            result = scanner.scan()
            snap = monitor.snapshot(result.normal.bytes, result.degraded.bytes, "实时预扫描")
            self._scan_result = result
            size_text = (
                f"正常包 {result.normal.files} 个 / {format_bytes(result.normal.bytes)}；"
                f"降级包 {result.degraded.files} 个 / {format_bytes(result.degraded.bytes)}"
            )
            self._log(f"[预扫描完成] {size_text}；满足正常={snap.normal_ok}")
            self._log("[预扫描完成] 已停止，等待用户确认；请点击“确认并开始备份”继续。")
            self._summary(
                f"{size_text}；满足正常={snap.normal_ok}；"
                "已停止，请确认后点击“确认并开始备份”。"
            )
            self.after(
                0,
                lambda: self.lbl_estimate.configure(
                    text=f"实时预计备份大小: {format_bytes(result.normal.bytes)}"
                ),
            )

        self._worker_run(work)

    def _do_pack(self) -> None:
        if self._scan_result is None:
            messagebox.showinfo("请先预扫描", "请先点击“实时预扫描”，确认扫描结果后再开始备份。")
            return
        if not self._validate_run_selection() or not self._save_config():
            return
        if self._current_scan_signature() != self._scan_signature:
            self._scan_result = None
            self._scan_signature = None
            self._summary("设置已变化，请重新执行实时预扫描。")
            messagebox.showinfo("扫描结果已过期", "设置已变化，请重新执行实时预扫描后再开始备份。")
            return
        self._log_backup_selection("备份")
        self._log("[备份] 使用已确认的预扫描结果，不重新扫描。")

        def work() -> None:
            cfg = self.cfg
            scheme = cfg.get_active_scheme()
            audit = make_audit(cfg)
            out = cfg.expanded_backup_root()
            out.mkdir(parents=True, exist_ok=True)
            monitor = SpaceMonitor(cfg, out, progress=self._log, log=audit.log)
            result = self._scan_result
            snap = monitor.snapshot(result.normal.bytes, result.degraded.bytes, "备份前复核")
            package_type = PackageType.NORMAL
            trigger = Trigger.NORMAL
            reason = ""
            if not snap.normal_ok:
                info = (
                    f"当前剩余: {format_bytes(snap.free_bytes)}\n"
                    f"空间预算: {format_bytes(snap.budget_bytes)}\n"
                    f"正常包预估: {format_bytes(result.normal.bytes)}\n"
                    f"降级包预估: {format_bytes(result.degraded.bytes)}\n"
                    f"缺口: {format_bytes(result.normal.bytes - snap.budget_bytes)}"
                )
                choice = self._ask_decision(info, cfg.space.decision_timeout_seconds, snap.degraded_ok)
                audit.log({"event": "space_decision_gui", "choice": choice})
                if choice in (None, "timeout"):
                    if snap.degraded_ok:
                        package_type, trigger, reason = PackageType.DEGRADED, Trigger.TIMEOUT, "超时自动降级"
                    else:
                        self._summary("降级包预估也超过预算，不再备份。")
                        return
                elif choice == "degrade":
                    package_type, trigger, reason = PackageType.DEGRADED, Trigger.USER, "用户选择降级"
                elif choice == "retry":
                    self._summary("请清理空间后重试。")
                    return
                elif choice == "location":
                    self._summary("请到“备份执行”更换备份输出目录后重试。")
                    return
                else:
                    self._summary("已取消本次备份。")
                    return
            packer = Packer(
                cfg,
                scheme,
                result,
                monitor,
                package_type,
                trigger,
                progress=self._log,
                percent=self._percent,
                degraded_reason=reason,
            )
            report = packer.pack()
            audit.log(report.to_dict())
            self._last_report = report
            self._scan_result = None
            self._scan_signature = None
            self._summary(
                f"{report.package_type.value} | {report.archive_path} | "
                f"{format_bytes(report.archive_bytes)}；下次备份请重新预扫描。"
            )
            self._refresh_dashboard()
            self._refresh_packages()

        self._worker_run(work)

    def _do_restore_precheck(self) -> None:
        package = Path(self.var_package.get()).expanduser()
        target = Path(self.var_target.get()).expanduser()
        if not package.exists() or not str(target):
            messagebox.showerror("参数错误", "请选择备份包和目标目录。")
            return

        def work() -> None:
            restorer = Restorer(self.cfg, package, target, conflict=self.var_conflict.get(), progress=self._log)
            pre = restorer.precheck()
            lines = [
                f"包类型: {pre['meta'].package_type.value}",
                f"预检通过: {pre['ok']}",
                f"冲突数: {pre['conflicts']}",
                f"校验: {pre['hash_detail']}",
            ]
            lines.extend(f"[错误] {e}" for e in pre["errors"])
            lines.extend(f"[缺失] {n}" for n in pre["notices"])
            lines.append("\n恢复计划（前 50 项）:")
            lines.extend(f"  [{a.action}] {a.rel} - {a.detail}" for a in restorer.plan()[:50])
            self.after(0, lambda: self._set_text(self.txt_restore, "\n".join(lines)))

        self._worker_run(work)

    def _do_restore(self) -> None:
        package = Path(self.var_package.get()).expanduser()
        target = Path(self.var_target.get()).expanduser()
        if not package.exists() or not str(target):
            messagebox.showerror("参数错误", "请选择备份包和目标目录。")
            return
        if not messagebox.askyesno("确认恢复", "将按相对路径恢复到目标目录，确认继续？"):
            return

        def work() -> None:
            restorer = Restorer(self.cfg, package, target, conflict=self.var_conflict.get(), progress=self._log)
            report = restorer.execute()
            make_audit(self.cfg).log(report.to_dict())
            lines = [
                f"成功 {report.restored} | 跳过 {report.skipped} | 覆盖 {report.overwritten} | "
                f"重命名 {report.renamed} | 失败 {len(report.failed)}",
                f"回滚: {report.rollback_done}",
                SELF_INSTALL_HINT,
            ]
            lines.extend(f"[失败] {f}" for f in report.failed)
            self.after(0, lambda: self._set_text(self.txt_restore, "\n".join(lines)))

        self._worker_run(work)

    # ------------------------------------------------------------------
    def _refresh_dashboard(self) -> None:
        cfg = self.cfg
        out = cfg.expanded_backup_root()
        try:
            import shutil

            free = shutil.disk_usage(str(out if out.exists() else Path.home())).free
            budget = int(free * cfg.space.budget_ratio)
            space_text = f"当前剩余 / 预算: {format_bytes(free)} / {format_bytes(budget)}"
        except OSError:
            space_text = "当前剩余 / 预算: 查询失败"
        self.lbl_root.configure(text=f"备份输出目录: {out}")
        self.lbl_space.configure(text=space_text)
        self.lbl_next_reminder.configure(
            text=f"下次提醒: 星期 {cfg.reminder.weekday} {cfg.reminder.time}"
        )
        if self._last_report is not None:
            self.lbl_last_backup.configure(
                text=f"上次备份: {self._last_report.package_type.value} | {self._last_report.archive_path}"
            )
        elif cfg.reminder.last_prompt_date:
            self.lbl_last_backup.configure(text=f"上次提醒: {cfg.reminder.last_prompt_date}")

    def _refresh_packages(self) -> None:
        self.lst_packages.delete(0, "end")
        out = self.cfg.expanded_backup_root()
        if not out.exists():
            return
        for path in sorted(out.iterdir()):
            if path.is_file() and path.suffix in (".zip", ".gz", ".incomplete"):
                self.lst_packages.insert("end", path.name)

    def _refresh_logs(self) -> None:
        from .audit import make_audit as _make

        events = _make(self.cfg).read_events(200)
        self._set_text(self.txt_audit, json.dumps(events, ensure_ascii=False, indent=2))

    def _export_report(self) -> None:
        target = filedialog.asksaveasfilename(
            title="导出报告", defaultextension=".json", filetypes=[("JSON", "*.json")]
        )
        if not target:
            return
        from .audit import make_audit as _make

        _make(self.cfg).export_report({"events": _make(self.cfg).read_events(500)}, Path(target))
        self._log(f"报告已导出: {target}")

    def _switch_run(self, _mode: str) -> None:
        self.nb.select(self.tabs["备份执行"])


def _placeholder() -> None:
    return None


def run_gui(config_path: Optional[str] = None) -> None:
    app = BackuperApp(config_path)
    app.mainloop()


if __name__ == "__main__":
    run_gui()
