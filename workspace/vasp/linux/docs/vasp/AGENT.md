# 独立诊断与结果分析 Agent

本项目保留昨日的终端 Agent：自然语言 → 明确目标 → 查询 → 调用 MCP → 核对回执和产物 → 回答。
它直接调用用户配置的模型 API 与本项目 query/analysis 服务，不经过 OpenClaw。

## 启动

```bash
./linux/bin/s_vasp_agent --doctor
./linux/bin/s_vasp_agent --project Pd
./linux/bin/s_vasp_agent Pd --allow-write
./linux/bin/s_vasp_agent Pd --allow-write --enable-extraction
```

前提是新工作区已有明确项目，并按部署说明设置新项目私有模型配置。初始工作区为空，不会自动识别旧项目的 Pd。
默认只读；--allow-write 开放派生分析与重绘；--enable-extraction 还要求用户配置 extraction_validated=true，默认 false。
--doctor 只检查配置是否完整及 MCP 发现，不请求在线模型，不能代替模型连通验收。

## 当前能力

查询项目/run/结果和当前账号 PBS 队列，检查结构与输入/结果清单，Bader 全元素及补充分析，已有 DOS/Band/COHP/ELF/CHGDIFF 重绘；启用并验收后可新增 DOS/Band 提取。
没有计算提交、取消、删除或任意 shell 工具，不因保留这些 CLI 代码就自动向模型开放。
现有对话理解与批次匹配继续保留，但不能宣称所有自然语言和长对话情况已覆盖。

已有115的 Pd-d/C-p 重绘可以自然描述能量范围。工具匹配仍应依据真实 exports；多个同类批次要选择，不默认最新。
每轮写入前重新查询目标 run；已有导出不要求 relaxed CONTCAR 或本地 DOSCAR。
工具返回失败或状态未知必须明确提醒，未知写入不能自动重试；成功产物检查存在、非空、位于选定 run/output。

终端支持中文编辑、方向键、进程内历史；/new 清空对话，/exit 退出。历史会话不自动恢复。
跨 run 的任务记录在 ~/.local/state/vasp-research-agent/agent/tasks，科学结果仍归所属 run。
日志不记录 Key 或隐藏思考。在线模型会收到问题、工具定义和必要工具结果，实际调用消耗模型服务额度。

## 后续 OpenClaw

本次没有创建或安装 Skill，没有修改 OpenClaw/MCP 客户端配置，也没有另建计算提交 MCP。
后续可让 OpenClaw 直接调用这些服务，复用诊断流程；独立 Agent 的每轮目标/权限策略不能假定自动继承，接入时仍须核对。
