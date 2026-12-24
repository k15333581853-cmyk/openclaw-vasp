---
name: runtime-support
description: 检查本机 VASP Skill 执行所需项目路径、Python 和 MCP/VESTA 环境及服务器配置条件，说明 OpenClaw/MiniMax 与独立终端 Agent 的区别；不自动改配置。
metadata: {"openclaw":{"os":["linux"]}}
---

# 运行支撑与环境检查

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 执行宿主

ROOT 必须是执行宿主上的当前项目。OpenClaw 可以使用 MiniMax 理解请求并调用工具，但 Skill 不提供 API Key、执行权限、服务器账号或付费模型连接。不要从 OpenClaw 再启动 s_vasp_agent，避免第二套模型循环和额外 API 消耗。

当前项目的根 .venv 执行计算及配套脚本；Matplotlib、VESTA MCP 各有独立环境，由 core/service_env.py 解析。缺环境或包就报告具体缺失，不静默切到旧项目解释器。

检查可用路径及工具 schema，不假定在 Codex 可见的 MCP 会自动出现在 OpenClaw。若沙箱看不到宿主 ROOT，报告路径/权限问题；不自行关闭沙箱、提升权限或修改配置。得到允许的宿主执行路径后才继续。

## 不泄露配置的检查

- 检查 ROOT、workspaces、根解释器及两个服务解释器是否存在。
- 服务配置为 ~/.config/vasp-research-agent/server_config.json；仅报告存在性与是否满足所需字段，不打印秘密值或整份配置。
- OpenClaw 的 MiniMax 配置归 OpenClaw；独立 Agent 的 agent.json 不作为本 Skill 的模型前提。分析/提取直调仍需各自业务依赖和明确授权。
- POTCAR、VASP、VASPKIT、Bader、LOBSTER、PBS、VESTA 是实际部署依赖；文件存在、MCP 能力发现、真实连接、真实计算分别记录。
- VESTA 图形环境与运行库不可用时停止原生绘图，不能用其他图假冒。

配套脚本 capabilities 不调用模型、不连接服务器：

```json
{"action":"capabilities"}
```

## 配置和传输边界

详细说明读 ROOT/linux/docs/server/LOCAL_SETUP.md。安装/注册属于单独部署工作，先检查已有状态再按用户授权合并，不覆盖全局命令、shell rc、OpenClaw 配置或其他客户端。

服务器传输优先使用现有阶段业务函数，路径从可信项目/run 派生。任意文件上传下载、远端 shell、删除或移动不因加载此 Skill 自动授权；只在用户明确范围内处理。不复制旧私有连接、不修改保留来源项目。删除计算 run 走 task-management 的 `delete` 动作（默认归档、清除需清单确认），不走这里的手工远端删除。

本 Skill 文件的存在只证明已编写，不证明已被目标 Agent 发现。使用只读 openclaw skills list/info/check 核对工作区与可见性，不通过付费模型调用来检查静态加载。

