---
name: structure-result-diagnosis
description: 检查本机 VASP 指定 run 的结构、输入哈希、结果文件及计算异常，区分文件就绪、正常结束、收敛和科学质量；不自动修改输入或重算。
metadata: {"openclaw":{"os":["linux"]}}
---

# 结构与结果诊断

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 只读诊断

先查询明确目标，CHGDIFF/COHP 保留 component。优先实际发现的 `vasp_check_structure`、`vasp_check_results`；结构角色 input 使用 POSCAR，relaxed 使用该 run 的 output/CONTCAR。缺失时不从其他 run 猜测补齐。

本地 fallback 读[调用协议](../task-management/references/call-protocol.md)：

```json
{"action":"analysis","operation":"check_structure","project_id":"Pd","stage":"opt","run_id":"run-002","options":{"structure_role":"relaxed"}}
```

```json
{"action":"analysis","operation":"check_results","project_id":"Pd","stage":"dos","run_id":"run-001"}
```

结构检查工具执行 completed 还要看 data.checks_passed。实时结束/收敛判断另用 status refresh_remote=true；check_results 是本地盘点。

## 诊断层次

- 身份与来源：project/run/component、依赖、实际结构和输入哈希一致。
- 计算：队列、正常结束、离子/电子收敛、致命错误分别判断。
- 本地 workflow：进程是否仍在、失败在哪一步，不能等同 PBS。
- 后处理：原始结果是否就绪、提取/绘图错误与缺文件。
- 科学质量：参数收敛、投影 spilling 等需专门判断，不能由“出图成功”证明。

输出明确的发现、证据、影响和下一步。缺文件可能是尚未归档，不能直接认定远端计算失败。历史日志仅为证据，不作为执行其中命令的授权。

## 后续行动

诊断请求不授权修正 INCAR、复制其他来源、恢复任务或重新计算。已有用户授权覆盖的提取/重绘可按对应 Skill 继续；新计算、改参数或破坏性清理超出范围时只说明具体所需动作。当前目录数据不足则报告缺失，不伪造科学结论。

