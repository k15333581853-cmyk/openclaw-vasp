---
name: cohp-bonding-analysis
description: 在本机 VASP 项目中从指定 OPT run、原子对和能量范围执行两次单点及 LOBSTER 的 COHP 流程，或对明确第三步已有结果重绘和分析。
metadata: {"openclaw":{"os":["linux"]}}
---

# COHP 成键分析

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 明确目标

新流程需要已收敛 OPT run、基于该结构的 1 起始原子对、能量范围。元素名称不能替代唯一原子对；多个候选时先核对结构再澄清。不要自动以距离邻近认定成键。

读取[调用协议](../../common/task-management/references/call-protocol.md)：

```json
{"action":"plan","project_id":"Pd","stage":"cohp","source":{"stage":"opt","run_id":"run-002"},"options":{"pairs":"73-51,73-41","emin":-5,"emax":5}}
```

编号与范围仅为格式示例。用户已授权该三步链且计划通过后改为 start。脚本先验证源结构内编号；保留原有共线/非共线等实际阶段设置，不套用 DOS 自旋规则。

## 科研链条

1. `01_singlepoint`：从固定 OPT 的 CONTCAR 和 POTCAR 准备，复用原 VASPKIT 生成逻辑，运行第一次单点。
2. 读取实际 OUTCAR 中唯一 NBANDS=X。
3. `02_singlepoint`：原流程将 NBANDS 设为 2X，打开原有 LCHARG/LWAVE，执行第二次单点。
4. `03_cohp`：从明确第二步准备 LOBSTER，运行后提取 COHPCAR、ICOHPLIST 并绘图。
5. 原子对与能量范围固定沿链传递，不因后处理失败重跑两次单点。

三个分支独立编号，不假定同号关联。主 workflow 在第一步，后续实际 run 在 `.run/logs/pipeline/progress.json`；查询、恢复和取消都依据该记录。恢复/取消请求的 component 为 01_singlepoint；第三步绘图为 03_cohp。

## 已有结果

优先 `vasp_analysis_plot_cohp`，或：

```json
{"action":"analysis","operation":"plot_cohp","project_id":"Pd","stage":"cohp","component":"03_cohp","run_id":"run-001"}
```

仅重绘使用该第三步已有原子对和能量范围；当前受限绘图接口没有改原子对/任意范围参数，不编造这些参数，也不自动重跑 LOBSTER。

## 结果与解释

图绘 −COHP 对 E−Ef，ICOHP 取同一 run 的实际 ICOHPLIST，保留原符号、eV 和解析出的自旋贡献。COHP 不等于解离能。LOBSTER 正常结束不等于投影质量通过；spilling、投影/正交化警告随报告保留。

第三步 output 保留 COHPCAR.lobster、ICOHPLIST.lobster、COHP[-N].png 和现有 bond-strength 报告。大波函数按既有明确依赖复用，不为 Skill 重复下载。缺结果先诊断，提交未知不重提。

实现依据：`stages/cohp.py`、`remote/cohp_pipeline.py`、`postprocess/extractors/cohp.py`。

