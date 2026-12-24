# OpenClaw VASP Agent

**Linux · Python · OpenClaw · MCP · [AGPL-3.0-only](LICENSE)**

面向材料计算的工作流助手。它把结构准备、PBS 作业跟踪、结果分析与绘图组织到同一个项目目录中。每次运行独立存放输入、输出和来源记录，便于从已有结果继续分析，或在任务中断后定位问题。

[计算流程](workspace/vasp/linux/docs/vasp/USAGE.md) · [运行目录](workspace/vasp/linux/docs/vasp/WORKSPACES.md) · [MCP 接入](workspace/vasp/linux/docs/mcp/USAGE.md) · [环境配置](workspace/vasp/linux/docs/server/LOCAL_SETUP.md)

## 可用工作流

| 任务 | 入口 | 主要产物 |
| --- | --- | --- |
| 结构优化和静态自洽 | `s_vasp_go`、`s_vasp_static` | 优化后结构、收敛检查与电荷密度 |
| 电荷分析 | `s_vasp_bader`、`s_vasp_chgdiff` | 原子电荷统计、差分电荷密度 |
| 电子结构 | `s_vasp_dos`、`s_vasp_band` | 态密度、能带数据与图形 |
| 局域化和成键 | `s_vasp_elf`、`s_vasp_cohp` | ELF 切片、LOBSTER 分析结果 |

例如，分析态密度时，先选定优化得到的结构，再选择对应的静态自洽结果作为 DOS 的输入。已有可用结果时可以直接进入后处理。各阶段的输入依赖见[使用指南](workspace/vasp/linux/docs/vasp/USAGE.md)。

## 快速开始

在 Linux 下准备 Git、Bash、Python 3 和 uv。先运行本地队列解析测试，不需要集群账号，也不会提交计算。

```bash
git clone https://github.com/k15333581853-cmyk/openclaw-vasp.git
cd openclaw-vasp/workspace/vasp
PYTHONPATH=linux:linux/vasp python3 -B -m unittest discover \
  -s linux/vasp/tests -p test_queue_status.py -q
```

然后安装本地依赖并查看查询入口。

```bash
bash linux/install.sh
./linux/bin/s_vasp_query --help
```

安装脚本为主程序、Matplotlib、VESTA 适配器分别创建虚拟环境，并在项目内建立命令链接。结构建模服务需要单独安装，见[建模说明](workspace/vasp/linux/docs/mcp/MODELING.md)。可选的离屏渲染组件需要 C 编译器、pkg-config 和 libpng 开发库。

## 接入 OpenClaw

1. 参照 [openclaw.example.json](openclaw.example.json)，将工作区和 Agent 目录改为本机绝对路径，按需合并五个 MCP 服务的配置。保留已有模型、渠道和权限设置。
2. 按[服务器配置说明](workspace/vasp/linux/docs/server/LOCAL_SETUP.md)设置独立的私有连接文件。检查 `YOUR_USER`、`YOUR_ACCOUNT`、`sample01`、模型地址和调度参数。凭据放在仓库之外。
3. 先用只读查询验证工作区、队列和远端路径。提交作业前，核对目标结构、计算模板、赝势、资源配额和上游运行编号。

## 代码结构

| 目录 | 职责 |
| --- | --- |
| [workspace/vasp/skills](workspace/vasp/skills) | 8 项科学计算技能与 7 项通用技能 |
| [agents/vasp/agent/workshop-skills](agents/vasp/agent/workshop-skills) | 环境核对、连接设置、工作流执行与计算监控 |
| [linux/vasp](workspace/vasp/linux/vasp) | CLI、计算阶段、远端作业、后处理、输入模板和测试 |
| [linux/mcp](workspace/vasp/linux/mcp) | 项目查询、结果分析、Matplotlib、VESTA 和结构建模服务 |
| [linux/docs](workspace/vasp/linux/docs) | 配置说明、工作区约定和运行示例 |

## 运行边界与许可

本仓库提供工作流代码和配置示例。运行实际计算需要自行准备有权使用的 VASP、赝势、计算集群及相应的第三方程序。部分模板还需要 `vdw_kernel.bindat`。仓库不包含这些文件、真实账号、会话、研究项目或计算结果。

Copyright © 2026 OpenClaw VASP Agent contributors. 自有代码按 [GNU AGPL 第 3 版](LICENSE) 发布。若通过网络向用户提供修改后的程序，须按第 13 条向这些用户提供获取对应源码的途径。外部软件及第三方依赖沿用各自许可。
