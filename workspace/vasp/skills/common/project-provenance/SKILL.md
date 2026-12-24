---
name: project-provenance
description: 定位本机 VASP 项目的 project、stage、component、run 与上游来源，处理多项目或多批次歧义及结果归属；适用于科研任务开始前的身份确认。
metadata: {"openclaw":{"os":["linux"]}}
---

# 项目与来源管理

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 目标解析

1. 从用户请求和可信会话上下文提取项目、阶段、分支、run；通过[查询](../query/SKILL.md)核实真实对象。
2. 查询来源字段、dependencies、source_*、结构哈希及实际路径，不按相同 run 编号推断关联。
3. 新阶段来源不明确时列可用候选；唯一且满足用户约束可以采用并说明，多候选仅询问缺失信息，不自动取最新。
4. 所有新计算使用新 run；编号由底层分配，不承诺计划中的预编号。重绘/分析保留已有 run 并追加批次。
5. 写入前重新核对目标与来源；记录中出现不一致、路径越界或未知提交时停止并说明。

## 身份与目录

阶段 opt/static/bader/chgdiff/dos/band/elf/cohp。CHGDIFF component 为 combined/substrate/adsorbate；COHP 为 01_singlepoint/02_singlepoint/03_cohp。run 使用 run-001 规范，超过三位保留真实编号。

每个 run 为 input、output、.run/run.json、.run/logs；计算数据放 workspaces，通用资料不放其中。源 CIF 与项目名可以不同。当前配套脚本仅支持同项目明确来源，不承诺跨项目依赖。

project.json 中基底/吸附物分组和默认远端路径是部署信息，不是模型可猜测的科学结论。需要变更时先明确用户意图与现有状态，再按单独配置任务处理，不为执行计算默默修改。

## 路由

八阶段细节读 ROOT/skills/scientific 下对应 SKILL.md；任务执行读[任务管理](../task-management/SKILL.md)，产物选择读[后处理](../result-postprocessing/SKILL.md)。无需一次读入所有阶段。

已存在整体本机 Skill 不表示本目录的细分工作流已完成真实运行验收。原项目只读保留，不能绑定为当前默认可写工作区。

