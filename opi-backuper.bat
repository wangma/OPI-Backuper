@echo off
REM OPI-Backuper Windows 启动脚本
REM 用法: opi-backuper.bat gui   /   opi-backuper.bat scan   /   opi-backuper.bat pack
setlocal
set "HERE=%~dp0"
python "%HERE%opi-backuper" %*
