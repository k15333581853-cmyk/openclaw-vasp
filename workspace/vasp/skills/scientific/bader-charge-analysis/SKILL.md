---
name: bader-charge-analysis
description: 在本机 VASP 项目中从指定差分完整体系运行 Bader 电荷处理，或分析已有 Bader run，输出全部元素统计及原子、元素、距离或最近邻补充分组。
metadata: {"openclaw":{"os":["linux"]}}
---

# Bader 电荷分析

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 先区分用户请求

- 新的 Bader 处理：从明确 `chgdiff/combined` 运行 chgsum 和 Bader，再分析。
- 已有 ACF/ZVAL 的统计或换分组：只分析已有 Bader run，不重跑 Bader 或 VASP。

读取[调用协议](../../common/task-management/references/call-protocol.md)。新处理使用：

```json
{"action":"plan","project_id":"Pd","stage":"bader","source":{"stage":"chgdiff","component":"combined","run_id":"run-001"},"options":{"groups":null}}
```

已授权该处理且计划通过后改为 start。配套脚本固定传入 source_run，绕开旧菜单自动寻找最新来源；沿用已有 Bader extractor 和工作流 actions，不修改电荷算法。

## 新处理步骤

1. 实时核对来源正常完成，核对源 POSCAR 及必需电荷文件。
2. 新建独立 Bader run，远端复用 CHGCAR、AECCAR0、AECCAR2、POTCAR、POSCAR。
3. 原流程执行 `chgsum.pl AECCAR0 AECCAR2`，再 `bader CHGCAR -ref CHGCAR_sum`。
4. 下载并核对 ACF、ZVAL、POSCAR，生成 charges 与全部元素基础统计。
5. 用户指定时，在同一报告追加补充分组。

这是远端电荷处理，不是新的 PBS VASP 计算；不能用缺 OUTCAR 判断 Bader 失败。

## 已有数据分析

优先发现并调用 `vasp_analyze_bader`；没有已连接 MCP 时，通过配套脚本 action=analysis、operation=analyze_bader 调用相同实现：

```json
{"action":"analysis","operation":"analyze_bader","project_id":"Pd","stage":"bader","run_id":"run-001","options":{"groups":[{"name":"near_Pd_C","elements":["C"],"center_elements":["Pd"],"cutoff_angstrom":2.5}]}}
```

这只是分组格式示例，不默认使用 2.5 Å。可选字段为 name、atoms、elements、center_atoms、center_elements、cutoff_angstrom 或 nearest_count。编号从目标 POSCAR 的 1 开始；距离与最近 N 互斥。最近邻边界等距时停止，不任意截断。

## 科学规则与产物

每次始终保留全部元素基础统计，补充分组不能替代基础结果。获得电子量=Bader电子数−ZVAL，净电荷符号相反；不将相对中性价电子的变化当成吸附前后两次计算的差值。周期性最小镜像距离邻近不直接证明成键，不把重叠分组总量直接相加。

ACF 坐标、原子顺序、ZVAL 和 POSCAR 必须匹配；旧结构回退只允许明确且哈希匹配的来源。报告在 `03_bader/<run>/output/analysis/analysis-NNN/`，含 atoms.tsv、groups.tsv、report.txt、analysis.json；参数与来源哈希在同 run 隐藏日志。不生成 Bader 图片。

实现依据：`postprocess/extractors/bader.py`、`postprocess/analysis/bader_analysis.py`。

