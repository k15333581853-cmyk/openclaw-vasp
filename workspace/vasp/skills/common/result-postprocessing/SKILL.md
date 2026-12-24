---
name: result-postprocessing
description: 对本机 VASP 已有结果选择分析、追加提取或重绘路径，管理明确导出批次和产物核验；具体 Bader、DOS、Band、COHP、ELF 与差分科学规则由对应工作流处理。
metadata: {"openclaw":{"os":["linux"]}}
---

# 结果后处理公共流程

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 选择动作

查询目标 run 和真实 exports，再按需求分流：

| 用户需求 | 操作 |
|---|---|
| 改能量范围、图样式，已有可用导出 | 重绘，不重新提取 |
| DOS 新原子/元素/轨道选择 | 追加 111/113/114/115 提取并自动绘图 |
| Band 没有 211 或用户明确重新提取 | 211 提取，再用返回批次绘图 |
| Bader 换统计分组 | 本地已有 ACF/ZVAL 分析 |
| COHP 已有结果出图 | 明确第三步 run，复用实际数据 |
| ELF/CHGDIFF 已有数据出图 | 原生 VESTA 渲染 |

读对应 ROOT/skills/scientific 下 Skill。多批次不默认最新；选择须符合用户说的轨道、原子和来源。没有数据时说明缺的是计算、同步、提取还是导出，不自动补算。

## 调用与参数

先发现 Analysis MCP 并读真实 schema、调用 capabilities；没有连接时使用[配套脚本协议](../task-management/references/call-protocol.md)的 analysis action。脚本 options 和 MCP 参数层级不同，不能混传。

DOS/Band 重绘必须 export_id；energy_range 是两个递增有限数。COHP/ELF/CHGDIFF 当前受限绘图工具没有任意通用输出路径/科学参数，不添加未支持字段。低层通用 Matplotlib/VESTA 能力不自动替代受限业务入口。

## 产物和失败核验

所有写入前重新核对 run，拒绝已知活动计算或流程。提取联网核实远端完成。仅工具退出码 0 不够，读取 status、warnings/error、data 及实际产物。

保留原有批次和顺序 plot-NNN/analysis-NNN，核验本次文件存在、非空、归属明确。数据、图放 output；调用参数和回执放 .run/logs。不能把旧图链接当作本次成功产物。

绘图失败保留数据，后续重绘不重算；提取失败检查部分批次及日志，写入结果未知先查现场，不自动重复创建批次。图像规则和数值处理继续采用各科学 Skill 的约定。

