"""图形设置界面（tkinter）。

界面分三个标签页：
1. 基本设置：扫描根目录、输出目录、压缩格式、大小上限等
2. 规则设置：文档后缀、项目标志、排除目录/文件/后缀、自定义 glob
3. 执行：扫描预览 + 一键打包，带进度条与日志

所有耗时操作放在后台线程，通过队列回传日志，避免界面卡死。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import List, Optional

from .config import Config, default_config_path
from .packer import Packer
from .scanner import Scanner, format_bytes


def _split_lines(text: str) -> List[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def _join_lines(items: List[str]) -> str:
    return "\n".join(items)


class BackuperApp(tk.Tk):
    def __init__(self, config_path: Optional[str] = None) -> None:
        super().__init__()
        self.title("OPI-Backuper — 项目与文档一键备份")
        self.geometry("900x680")
        self.minsize(760, 560)

        self.config_path = Path(config_path).expanduser() if config_path else default_config_path()
        self.cfg = Config.load(self.config_path)

        self._log_queue: "queue.Queue[str]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._scan_result = None

        self._build_ui()
        self._load_into_ui()
        self.after(100, self._drain_log)

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        self.tab_basic = ttk.Frame(nb)
        self.tab_rules = ttk.Frame(nb)
        self.tab_run = ttk.Frame(nb)
        nb.add(self.tab_basic, text="基本设置")
        nb.add(self.tab_rules, text="规则设置")
        nb.add(self.tab_run, text="执行")

        self._build_basic(self.tab_basic)
        self._build_rules(self.tab_rules)
        self._build_run(self.tab_run)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="保存配置", command=self._save_config).pack(side="left")
        ttk.Button(bar, text="恢复默认", command=self._reset_defaults).pack(side="left", padx=6)
        ttk.Label(bar, text=f"配置文件: {self.config_path}", foreground="#666").pack(
            side="right"
        )

    def _build_basic(self, parent: ttk.Frame) -> None:
        pad = {"padx": 6, "pady": 4}

        # 扫描根目录
        lf = ttk.LabelFrame(parent, text="扫描根目录（每行一个，支持 ~）")
        lf.pack(fill="both", expand=True, **pad)
        self.txt_roots = tk.Text(lf, height=7, wrap="none")
        self.txt_roots.pack(fill="both", expand=True, padx=4, pady=4)
        row = ttk.Frame(lf)
        row.pack(fill="x", padx=4, pady=(0, 4))
        ttk.Button(row, text="添加目录…", command=self._add_root).pack(side="left")
        ttk.Button(row, text="添加家目录", command=lambda: self._append_root("~")).pack(
            side="left", padx=4
        )

        # 输出
        lf2 = ttk.LabelFrame(parent, text="输出")
        lf2.pack(fill="x", **pad)
        r1 = ttk.Frame(lf2)
        r1.pack(fill="x", padx=4, pady=4)
        ttk.Label(r1, text="输出目录:").pack(side="left")
        self.var_output = tk.StringVar()
        ttk.Entry(r1, textvariable=self.var_output).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r1, text="浏览…", command=self._pick_output).pack(side="left")

        r2 = ttk.Frame(lf2)
        r2.pack(fill="x", padx=4, pady=4)
        ttk.Label(r2, text="压缩格式:").pack(side="left")
        self.var_format = tk.StringVar(value="zip")
        ttk.Combobox(
            r2, textvariable=self.var_format, values=["zip", "tar.gz"], width=10, state="readonly"
        ).pack(side="left", padx=4)
        ttk.Label(r2, text="压缩级别(0-9):").pack(side="left", padx=(12, 0))
        self.var_level = tk.IntVar(value=6)
        ttk.Spinbox(r2, from_=0, to=9, textvariable=self.var_level, width=5).pack(side="left", padx=4)
        ttk.Label(r2, text="单文件上限(MB, 0=不限):").pack(side="left", padx=(12, 0))
        self.var_maxsize = tk.IntVar(value=200)
        ttk.Spinbox(r2, from_=0, to=100000, increment=50, textvariable=self.var_maxsize, width=8).pack(
            side="left", padx=4
        )

        r3 = ttk.Frame(lf2)
        r3.pack(fill="x", padx=4, pady=4)
        ttk.Label(r3, text="压缩包前缀:").pack(side="left")
        self.var_prefix = tk.StringVar(value="opi-backup")
        ttk.Entry(r3, textvariable=self.var_prefix, width=20).pack(side="left", padx=4)

        # 类别开关
        lf3 = ttk.LabelFrame(parent, text="备份类别")
        lf3.pack(fill="x", **pad)
        self.var_inc_docs = tk.BooleanVar(value=True)
        self.var_inc_projects = tk.BooleanVar(value=True)
        self.var_inc_loose = tk.BooleanVar(value=True)
        self.var_manifest = tk.BooleanVar(value=True)
        self.var_restore = tk.BooleanVar(value=True)
        self.var_follow = tk.BooleanVar(value=False)
        self.var_abs_layout = tk.BooleanVar(value=False)
        ttk.Checkbutton(lf3, text="包含项目", variable=self.var_inc_projects).grid(
            row=0, column=0, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(lf3, text="包含文档", variable=self.var_inc_docs).grid(
            row=0, column=1, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(lf3, text="包含散落文档（项目外）", variable=self.var_inc_loose).grid(
            row=0, column=2, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(lf3, text="生成 MANIFEST.json", variable=self.var_manifest).grid(
            row=1, column=0, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(lf3, text="生成 restore.sh", variable=self.var_restore).grid(
            row=1, column=1, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(lf3, text="跟随符号链接", variable=self.var_follow).grid(
            row=1, column=2, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(
            lf3, text="压缩包内保留绝对路径结构", variable=self.var_abs_layout
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=2)

    def _build_rules(self, parent: ttk.Frame) -> None:
        pad = {"padx": 6, "pady": 4}
        grid = ttk.Frame(parent)
        grid.pack(fill="both", expand=True, **pad)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        grid.rowconfigure(0, weight=1)
        grid.rowconfigure(1, weight=1)

        def make_box(r, c, title, height=8):
            lf = ttk.LabelFrame(grid, text=title)
            lf.grid(row=r, column=c, sticky="nsew", padx=4, pady=4)
            txt = tk.Text(lf, height=height, wrap="none")
            txt.pack(fill="both", expand=True, padx=4, pady=4)
            return txt

        self.txt_doc_exts = make_box(0, 0, "文档后缀（每行一个，如 .md）")
        self.txt_markers = make_box(0, 1, "项目标志文件（命中即视为项目根）")
        self.txt_ex_dirs = make_box(1, 0, "排除目录名（每行一个）")
        self.txt_ex_files = make_box(1, 1, "排除文件名 / 后缀（每行一个）")

        lf = ttk.LabelFrame(parent, text="自定义规则（glob，每行一个）")
        lf.pack(fill="x", **pad)
        r = ttk.Frame(lf)
        r.pack(fill="x", padx=4, pady=4)
        ttk.Label(r, text="额外排除:").grid(row=0, column=0, sticky="nw")
        self.txt_extra_ex = tk.Text(r, height=3, wrap="none")
        self.txt_extra_ex.grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Label(r, text="强制包含:").grid(row=1, column=0, sticky="nw")
        self.txt_extra_in = tk.Text(r, height=3, wrap="none")
        self.txt_extra_in.grid(row=1, column=1, sticky="ew", padx=4)
        r.columnconfigure(1, weight=1)

    def _build_run(self, parent: ttk.Frame) -> None:
        pad = {"padx": 6, "pady": 4}
        bar = ttk.Frame(parent)
        bar.pack(fill="x", **pad)
        self.btn_scan = ttk.Button(bar, text="扫描预览", command=self._do_scan)
        self.btn_scan.pack(side="left")
        self.btn_pack = ttk.Button(bar, text="一键打包", command=self._do_pack)
        self.btn_pack.pack(side="left", padx=6)
        self.btn_open = ttk.Button(bar, text="打开输出目录", command=self._open_output)
        self.btn_open.pack(side="left")

        self.progress = ttk.Progressbar(parent, mode="determinate", maximum=100)
        self.progress.pack(fill="x", **pad)

        self.lbl_summary = ttk.Label(parent, text="尚未扫描。", foreground="#333")
        self.lbl_summary.pack(fill="x", padx=6)

        lf = ttk.LabelFrame(parent, text="日志")
        lf.pack(fill="both", expand=True, **pad)
        self.txt_log = tk.Text(lf, height=18, wrap="word", state="disabled")
        self.txt_log.pack(fill="both", expand=True, side="left", padx=(4, 0), pady=4)
        sb = ttk.Scrollbar(lf, command=self.txt_log.yview)
        sb.pack(side="right", fill="y", pady=4)
        self.txt_log.configure(yscrollcommand=sb.set)

    # ------------------------------------------------------------------
    # 配置 <-> UI
    # ------------------------------------------------------------------
    def _load_into_ui(self) -> None:
        c = self.cfg
        self.txt_roots.delete("1.0", "end")
        self.txt_roots.insert("1.0", _join_lines(c.scan_roots))
        self.var_output.set(c.output_dir)
        self.var_format.set(c.archive_format)
        self.var_level.set(c.compression_level)
        self.var_maxsize.set(c.max_file_size_mb)
        self.var_prefix.set(c.archive_prefix)
        self.var_inc_docs.set(c.include_docs)
        self.var_inc_projects.set(c.include_projects)
        self.var_inc_loose.set(c.include_loose_docs)
        self.var_manifest.set(c.write_manifest)
        self.var_restore.set(c.write_restore_script)
        self.var_follow.set(c.follow_symlinks)
        self.var_abs_layout.set(c.keep_absolute_layout)

        self.txt_doc_exts.delete("1.0", "end")
        self.txt_doc_exts.insert("1.0", _join_lines(c.doc_exts))
        self.txt_markers.delete("1.0", "end")
        self.txt_markers.insert("1.0", _join_lines(c.project_markers))
        self.txt_ex_dirs.delete("1.0", "end")
        self.txt_ex_dirs.insert("1.0", _join_lines(c.exclude_dirs))
        self.txt_ex_files.delete("1.0", "end")
        self.txt_ex_files.insert("1.0", _join_lines(c.exclude_files + c.exclude_exts))
        self.txt_extra_ex.delete("1.0", "end")
        self.txt_extra_ex.insert("1.0", _join_lines(c.extra_excludes))
        self.txt_extra_in.delete("1.0", "end")
        self.txt_extra_in.insert("1.0", _join_lines(c.extra_includes))

    def _collect_from_ui(self) -> Config:
        c = self.cfg
        c.scan_roots = _split_lines(self.txt_roots.get("1.0", "end"))
        c.output_dir = self.var_output.get().strip() or "~/opi-backups"
        c.archive_format = self.var_format.get()
        c.compression_level = int(self.var_level.get())
        c.max_file_size_mb = int(self.var_maxsize.get())
        c.archive_prefix = self.var_prefix.get().strip() or "opi-backup"
        c.include_docs = bool(self.var_inc_docs.get())
        c.include_projects = bool(self.var_inc_projects.get())
        c.include_loose_docs = bool(self.var_inc_loose.get())
        c.write_manifest = bool(self.var_manifest.get())
        c.write_restore_script = bool(self.var_restore.get())
        c.follow_symlinks = bool(self.var_follow.get())
        c.keep_absolute_layout = bool(self.var_abs_layout.get())

        c.doc_exts = _split_lines(self.txt_doc_exts.get("1.0", "end"))
        c.project_markers = _split_lines(self.txt_markers.get("1.0", "end"))
        c.exclude_dirs = _split_lines(self.txt_ex_dirs.get("1.0", "end"))
        files_and_exts = _split_lines(self.txt_ex_files.get("1.0", "end"))
        c.exclude_files = [x for x in files_and_exts if not x.startswith(".")]
        c.exclude_exts = [x for x in files_and_exts if x.startswith(".")]
        c.extra_excludes = _split_lines(self.txt_extra_ex.get("1.0", "end"))
        c.extra_includes = _split_lines(self.txt_extra_in.get("1.0", "end"))
        return c

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------
    def _add_root(self) -> None:
        d = filedialog.askdirectory(title="选择扫描根目录")
        if d:
            self._append_root(d)

    def _append_root(self, path: str) -> None:
        cur = self.txt_roots.get("1.0", "end").strip()
        if path in _split_lines(cur):
            return
        if cur:
            self.txt_roots.insert("end", "\n" + path)
        else:
            self.txt_roots.insert("1.0", path)

    def _pick_output(self) -> None:
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.var_output.set(d)

    def _save_config(self) -> None:
        cfg = self._collect_from_ui()
        cfg.save(self.config_path)
        self._log(f"配置已保存: {self.config_path}")

    def _reset_defaults(self) -> None:
        if messagebox.askyesno("恢复默认", "确定要恢复所有设置为默认值吗？"):
            self.cfg = Config()
            self._load_into_ui()
            self._log("已恢复默认设置（尚未保存）。")

    def _open_output(self) -> None:
        out = Path(self.var_output.get()).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        try:
            import subprocess
            import sys

            if sys.platform.startswith("win"):
                import os

                os.startfile(str(out))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(out)])
            else:
                subprocess.Popen(["xdg-open", str(out)])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打开失败", str(exc))

    # ------------------------------------------------------------------
    # 后台任务
    # ------------------------------------------------------------------
    def _busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.btn_scan.configure(state=state)
        self.btn_pack.configure(state=state)

    def _do_scan(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        cfg = self._collect_from_ui()
        self._busy(True)
        self.progress["value"] = 0
        self._log("开始扫描…")

        def work():
            try:
                scanner = Scanner(cfg, progress=self._log)
                result = scanner.scan()
                self._scan_result = result
                self._log(
                    f"扫描完成：项目 {len(result.projects)} 个，文件 {result.file_count} 个，"
                    f"共 {format_bytes(result.total_bytes)}"
                )
                self._set_summary(
                    f"项目 {len(result.projects)} 个 | 文件 {result.file_count} 个 | "
                    f"{format_bytes(result.total_bytes)} | 跳过目录 {result.skipped_dirs} / "
                    f"文件 {result.skipped_files}"
                )
            except Exception as exc:  # noqa: BLE001
                self._log(f"扫描出错: {exc}")
            finally:
                self.after(0, lambda: self._busy(False))

        self._worker = threading.Thread(target=work, daemon=True)
        self._worker.start()

    def _do_pack(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        cfg = self._collect_from_ui()
        cfg.save(self.config_path)
        self._busy(True)
        self.progress["value"] = 0
        self._log("开始打包…")

        def work():
            try:
                scanner = Scanner(cfg, progress=self._log)
                result = scanner.scan()
                if result.file_count == 0:
                    self._log("没有可打包的文件。")
                    return
                packer = Packer(
                    cfg,
                    progress=self._log,
                    percent=lambda p: self.after(0, lambda: self.progress.configure(value=p)),
                )
                pr = packer.pack(result)
                self._log(f"打包完成: {pr.archive_path}")
                self._set_summary(
                    f"完成 | {pr.file_count} 个文件 | 原始 {format_bytes(pr.total_bytes)} | "
                    f"压缩包 {format_bytes(pr.archive_bytes)} | 用时 {pr.duration_s:.1f}s"
                )
            except Exception as exc:  # noqa: BLE001
                self._log(f"打包出错: {exc}")
            finally:
                self.after(0, lambda: self._busy(False))

        self._worker = threading.Thread(target=work, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------
    # 日志
    # ------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        self._log_queue.put(msg)

    def _set_summary(self, text: str) -> None:
        self.after(0, lambda: self.lbl_summary.configure(text=text))

    def _drain_log(self) -> None:
        try:
            while True:
                msg = self._log_queue.get_nowait()
                self.txt_log.configure(state="normal")
                self.txt_log.insert("end", msg + "\n")
                self.txt_log.see("end")
                self.txt_log.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain_log)


def run_gui(config_path: Optional[str] = None) -> None:
    app = BackuperApp(config_path)
    app.mainloop()


if __name__ == "__main__":
    run_gui()
