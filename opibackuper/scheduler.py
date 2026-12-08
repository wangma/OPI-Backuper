"""周四 23:00 提醒调度脚本生成（只生成文件，不安装、不执行）。"""

from __future__ import annotations

from pathlib import Path
from typing import Dict

from .config import Config, default_config_path


def _entry_command(config_path: Path) -> str:
    script = Path(__file__).resolve().parent.parent / "opi-backuper"
    return (
        f"/usr/bin/env python3 {str(script)!r} remind --config {str(config_path)!r}"
    )


def cron_line(config_path: Path) -> str:
    return f"0 23 * * 4 {_entry_command(config_path)}"


def systemd_service(config_path: Path) -> str:
    return (
        "[Unit]\n"
        "Description=OPI-Backuper Thursday reminder\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={_entry_command(config_path)}\n"
    )


def systemd_timer() -> str:
    return (
        "[Unit]\n"
        "Description=OPI-Backuper Thursday 23:00 reminder\n"
        "[Timer]\n"
        "OnCalendar=Thu 23:00\n"
        "Persistent=true\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def windows_task_script(config_path: Path) -> str:
    script = Path(__file__).resolve().parent.parent / "opi-backuper.bat"
    action = f'python "{script}" remind --config "{config_path}"'
    return (
        "$Action = New-ScheduledTaskAction -Execute 'cmd.exe' "
        f"-Argument '/c {action}'\n"
        "$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Thursday -At 23:00\n"
        "Register-ScheduledTask -TaskName 'OPI-Backuper-Thursday-Reminder' "
        "-Action $Action -Trigger $Trigger -Description 'OPI-Backuper weekly reminder'\n"
    )


def generate_files(config: Config, output_dir: Path) -> Dict[str, Path]:
    """写出调度脚本文件；调用方需自行决定是否安装到系统。"""
    out = Path(output_dir) / "scheduler"
    out.mkdir(parents=True, exist_ok=True)
    cfg_path = default_config_path()
    files = {
        "cron.txt": out / "cron.txt",
        "opi-backuper.service": out / "opi-backuper.service",
        "opi-backuper.timer": out / "opi-backuper.timer",
        "install-task.ps1": out / "install-task.ps1",
    }
    files["cron.txt"].write_text(cron_line(cfg_path) + "\n", encoding="utf-8")
    files["opi-backuper.service"].write_text(systemd_service(cfg_path), encoding="utf-8")
    files["opi-backuper.timer"].write_text(systemd_timer(), encoding="utf-8")
    files["install-task.ps1"].write_text(windows_task_script(cfg_path), encoding="utf-8")
    readme = out / "README.txt"
    readme.write_text(
        "这些文件仅用于参考和手动安装，程序不会自动写入系统调度。\n"
        "Linux cron: 将 cron.txt 内容加入 crontab。\n"
        "Linux systemd: 将 service/timer 放到 ~/.config/systemd/user 后启用。\n"
        "Windows: 以管理员身份运行 install-task.ps1。\n",
        encoding="utf-8",
    )
    files["README.txt"] = readme
    return files
