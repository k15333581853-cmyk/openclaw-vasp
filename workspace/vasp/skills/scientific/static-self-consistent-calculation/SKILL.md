---
name: static-self-consistent-calculation
description: 在本机 VASP 项目中从指定已收敛 OPT run 启动 Static 静态自洽，检查进度、恢复流程和核对 CHGCAR 等归档结果。
metadata: {"openclaw":{"os":["linux"]}}
---

# Static 静态自洽

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 目标与调用

明确项目及已收敛 OPT run；缺来源时先查询候选，不能自动取最新。读取[调用协议](../../common/task-management/references/call-protocol.md)，由当前工具执行：

```json
{"action":"plan","project_id":"Pd","stage":"static","source":{"stage":"opt","run_id":"run-002"},"options":{}}
```

用户已授权该来源的新静态计算、计划无误时，将 action 改为 start，执行一次。缺优化结果不自动补跑 OPT。

## 科研步骤

1. 复用指定 OPT 的 CONTCAR、POTCAR、PBS 和当前阶段所需文件，CONTCAR 转新 POSCAR。
2. 复用现有静态准备逻辑，经服务器 VASPKIT 生成输入并应用既有阶段规则。
3. 上传并提交独立 Static run，等待正常结束和电子收敛。
4. 归档 OUTCAR、CONTCAR、CHGCAR，供指定 DOS/Band 来源引用；不出图。

当前实现包含 ISPIN=2、MAGMOM、LMAXMIX、LORBIT、LCHARG 和 ISMEAR 的已有规则。编写或执行 Skill 不重新选择物理参数，不用旧非自旋电荷冒充相容自旋来源。

## 完成、恢复与产物

检查实时计算正常结束、电子收敛；本地 historical completed 不能冒充实时核实。产物在 `02_static/<run>/output/`。CHGCAR 文件存在仍需来源与输入相容校验。

中断按[任务管理](../../common/task-management/SKILL.md)恢复原 workflow；已有归档不保证被同步函数重新下载或更新。不能为查看进度再 start。

实现依据：`linux/vasp/stages/static.py`、`remote/workflow_runner.py`。

