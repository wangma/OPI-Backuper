# OPI-Backuper

> 一键打包系统内的**编程项目**与**文档**，剔除系统文件、编译中间产物等冗余内容，生成精简的备份压缩包。

## 背景

我们曾用整盘镜像的方式备份 Orange Pi 系统，结果 TF 卡被塞满大量系统文件、编译缓存、虚拟环境等，
真正有价值的**项目源码**和**文档**只占很小一部分。OPI-Backuper 的目标是：

- **只备份关键信息**：项目源码、Markdown/文档、配置脚本等；
- **自动剔除冗余**：`.git` 内部数据、`node_modules`、`__pycache__`、`build/`、`*.o`、`*.so`、镜像文件等；
- **一键操作**：提供图形设置界面 + 命令行两种方式；
- **可还原**：压缩包内附带 `MANIFEST.json`（记录每个文件的原始位置）与 `restore.sh`。

## 特性

- 🔍 **智能识别项目**：通过 `.git`、`package.json`、`pyproject.toml`、`CMakeLists.txt`、`package.xml`(ROS) 等标志文件自动发现项目根；
- 📄 **文档收集**：`.md` / `.pdf` / `.docx` / `.txt` 等散落文档一并收集；
- 🚫 **可配置排除规则**：目录名、文件名、后缀、自定义 glob，全部不区分大小写；
- 📦 **两种格式**：`zip`（跨平台）与 `tar.gz`（Linux 友好）；
- 🖥️ **图形界面**：tkinter 实现，无需额外依赖，三个标签页（基本设置 / 规则设置 / 执行）；
- ⌨️ **命令行**：适合脚本化、定时任务；
- 📝 **清单与还原**：`MANIFEST.json` + `restore.sh`。

## 环境要求

- Python **3.8+**
- 图形界面需要 `tkinter`（多数 Linux 发行版需 `sudo apt install python3-tk`）
- 无第三方依赖

## 快速开始

```bash
git clone https://github.com/wangma/OPI-Backuper.git
cd OPI-Backuper

# 方式一：直接运行（无需安装）
./opi-backuper gui      # 打开图形设置界面
./opi-backuper scan     # 扫描预览
./opi-backuper pack     # 扫描并打包

# 方式二：安装为命令
pip install -e .
opi-backuper gui
```

Windows 下使用 `opi-backuper.bat gui`。

## 图形界面

| 标签页 | 内容 |
| --- | --- |
| **基本设置** | 扫描根目录、输出目录、压缩格式/级别、单文件大小上限、备份类别开关 |
| **规则设置** | 文档后缀、项目标志文件、排除目录/文件/后缀、自定义 glob（额外排除 / 强制包含） |
| **执行** | 扫描预览、一键打包、进度条、实时日志、打开输出目录 |

配置保存在 `~/.config/opi-backuper/config.json`（Windows 为 `%USERPROFILE%\.config\opi-backuper\config.json`），
也可用 `-c/--config` 指定。

## 命令行

```bash
opi-backuper scan                       # 扫描并预览
opi-backuper scan --list                # 列出所有待打包文件
opi-backuper pack                       # 打包
opi-backuper pack --format tar.gz       # 指定格式
opi-backuper pack --output ~/backups    # 指定输出目录
opi-backuper pack --root ~/project --root ~/Documents
opi-backuper pack --max-size 100        # 单文件上限 100MB
opi-backuper pack --dry-run             # 只扫描不打包
opi-backuper config --init              # 生成默认配置
opi-backuper config --show              # 查看当前配置
```

## 默认规则说明

### 项目识别标志（命中任一即视为项目根）

`.git`、`package.json`、`pyproject.toml`、`setup.py`、`requirements.txt`、`Cargo.toml`、`go.mod`、
`CMakeLists.txt`、`Makefile`、`meson.build`、`pom.xml`、`build.gradle`、`platformio.ini`、
`package.xml`(ROS)、`*.sln`、`*.csproj`、`*.ino` 等。

### 默认排除

- **目录**：`.git`、`node_modules`、`__pycache__`、`.venv`、`venv`、`build`、`dist`、`target`、
  `CMakeFiles`、`devel`、`install`、`log`、`.cache`、`.idea`、`.vscode`、`snap`、`lost+found` 等；
- **后缀**：`.o`、`.so`、`.a`、`.pyc`、`.class`、`.log`、`.tmp`、`.iso`、`.img`、`.deb`、`.zip`、
  媒体文件等；
- **文件**：`.DS_Store`、`Thumbs.db`、`desktop.ini` 等。

> 所有规则都可以在图形界面「规则设置」中修改，或直接编辑 JSON 配置。

## 压缩包结构

```
opi-backup-<host>-<时间戳>.zip
├── <扫描根相对路径>/...        # 项目与文档
├── MANIFEST.json               # 清单：每个文件的原始绝对路径、大小、所属项目
└── restore.sh                  # 还原提示脚本
```

同时会在压缩包旁生成 `*.manifest.json`，便于不打开压缩包也能检索。

## 还原

1. 解压压缩包；
2. 查看 `MANIFEST.json` 中每个文件的 `source` 字段（原始绝对路径）；
3. 按需复制回原位置，或直接解压到 `/`（若启用了「保留绝对路径结构」）。

## 项目结构

```
OPI-Backuper/
├── opibackuper/
│   ├── __init__.py
│   ├── config.py     # 配置模型与默认规则
│   ├── scanner.py    # 扫描器：发现项目与文档、应用排除规则
│   ├── packer.py     # 打包器：zip / tar.gz + 清单 + 还原脚本
│   ├── cli.py        # 命令行入口
│   └── gui.py        # tkinter 图形界面
├── opi-backuper      # 免安装启动脚本（Linux/macOS）
├── opi-backuper.bat  # 免安装启动脚本（Windows）
├── pyproject.toml
└── README.md
```

## 开发状态

- [x] 配置模型与默认规则
- [x] 扫描器（项目 / 文档发现、排除规则）
- [x] 打包器（zip / tar.gz、清单、还原脚本）
- [x] 命令行
- [x] 图形界面
- [ ] 在目标 Orange Pi 系统上实测（待更换系统后进行）

## License

MIT
