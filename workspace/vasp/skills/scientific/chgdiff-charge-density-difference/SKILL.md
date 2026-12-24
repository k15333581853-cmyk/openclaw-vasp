---
name: chgdiff-charge-density-difference
description: 在本机 VASP 项目中从指定 OPT run 执行完整体系、基底、吸附物三分支差分电荷流程，或对已有 combined 差分数据进行 VESTA 原生重绘。
metadata: {"openclaw":{"os":["linux"]}}
---

# CHGDIFF 差分电荷

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 目标与调用

明确项目、已收敛 OPT 来源，以及基底和吸附物的真实身份。检查 project.json 中分组与用户体系一致；现有按元素划分不能表达的分组不得猜测或自动编辑配置。

读取[调用协议](../../common/task-management/references/call-protocol.md)：

```json
{"action":"plan","project_id":"Pd","stage":"chgdiff","source":{"stage":"opt","run_id":"run-002"},"options":{}}
```

已授权三体系新计算且计划通过后改为 start。计划只查本地条件；准备会创建输入及可能联机操作，不能当只读预览。

## 科研步骤

1. 从固定 OPT 准备 combined、substrate、adsorbate 三个同级分支。
2. 复用原三体系输入一致性校验，核对结构、晶胞、网格和计算设置。
3. 分别提交并记录 Job ID，全部正常结束且收敛后才能推进。
4. 完整体系减基底减吸附物，提取 CHGDIFF.vasp。
5. 调用现有 VESTA 原生黄/青等值面导出。

流程主身份为 `chgdiff/combined/<run>`。后续查询必须保留各分支身份；取消按[任务管理](../../common/task-management/SKILL.md)处理全部绑定分支，部分失败不说全部取消成功。

## 已有结果重绘

优先工具 `vasp_analysis_plot_chgdiff(project_id, run_id)`，或配套脚本：

```json
{"action":"analysis","operation":"plot_chgdiff","project_id":"Pd","stage":"chgdiff","component":"combined","run_id":"run-001"}
```

重绘不重算三体系、不重新合成缺失原始差分。若只有分支数据却没有合并结果，先报告缺口，再判断用户是否授权已有结果提取；不将重绘扩大为重新计算。

## 图像与验收

黄色积累、青色耗尽，保留 VESTA 原生自动阈值，不能声称已应用固定数值。隐藏晶胞与坐标轴，保持原缩放/白边规则，不拉伸或裁掉结构。阈值单位与解释见 ROOT/linux/docs/vasp/CHGDIFF_THRESHOLD.md；颜色面积不等于定量电子转移。

差分在 combined run 的 `output/CHGDIFF.vasp`，图片为 `output/vesta/plot-NNN/CHGDIFF.png`。未完成历史图目录由受限分析入口拒绝，不能自动清理。失败保留来源和日志。

实现依据：`stages/chgdiff.py`、`cli/chgdiff.py:step_validate`、`postprocess/extractors/chgdiff.py`。

