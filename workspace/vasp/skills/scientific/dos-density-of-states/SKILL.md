---
name: dos-density-of-states
description: 在本机 VASP 项目中从指定已收敛 OPT 自动执行 Static→DOS 组合工作流，追加 VASPKIT 111/113/114/115 提取，或对明确批次进行元素、原子、轨道与自旋 DOS 重绘。
metadata: {"openclaw":{"os":["linux"]}}
---

# DOS 态密度

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 先判断新计算、提取或重绘

新计算需要明确已收敛 OPT run；“计算 DOS”默认授权完成必要的 Static→DOS 链，不需要用户另说“先算 Static”。同一 OPT 只有一个已收敛且兼容的 Static 时直接复用；没有时新建 Static；多个候选时列出并询问，不能默认选最新。追加提取需要已完成 DOS run；重绘还需要该 run 的 export_id。已存在可用导出时优先复用，不默认选最新批次。用户只要求绘图，不授权重新计算。

**强制入口**：收到“算 DOS”等新计算请求时，只能以 `stage=dos` 调用 `skills/common/task-management/scripts/vasp_workflow.py`。不得先单独提交 Static，不得修改科研源码/模板来“修复后重算”，不得自行解除项目停止围栏。入口返回停止、来源不兼容或候选不唯一时停止并报告。

按用户说法选择策略，不要求用户记参数名：

- “算 DOS”：`static_policy=reuse_or_create`；相同请求返回已有链，不重复计算。
- “重新算 DOS”：仍用 `reuse_or_create`，但使用本次明确重算的固定 `repeat_token` 新建 DOS；可用 Static 继续复用。
- “重新算 Static 和 DOS”“整条重算”：`static_policy=force_new`，并使用本次固定 `repeat_token`；跳过已有 Static，新建完整链。
- 同一次重算因网络或模型错误重试时必须复用原 `repeat_token`，不能生成新 token。

读取[调用协议](../../common/task-management/references/call-protocol.md)，新计算示例：

```json
{"action":"plan","project_id":"Pd","stage":"dos","source":{"stage":"opt","run_id":"run-001"},"options":{"static_policy":"reuse_or_create","requests":[{"task":"115","selections":[{"atoms":"Pd","orbitals":"d"},{"atoms":"C","orbitals":"p"}]}],"energy_range":[-3,3]}}
```

将示例元素替换为真实结构。用户已授权且计划通过后改为 start。调用脚本在分配 run 前验证选择并实时核实 OPT；随后新建独立 Static run，正常结束、电子收敛并归档 CHGCAR 后只启动一次 DOS。Static 失败、未收敛、停止或结果不明时不启动 DOS。底层继续校验自旋和 CHGCAR 相容性。

## 提取选择

| 任务 | 含义 |
|---|---|
| 111 | 全体系总 DOS，不带 selections |
| 113 | 按元素分别，不带 selections |
| 114 | 一组原子/元素求和，如 Pd C 是合计，不是分别比较 |
| 115 | 多组原子/元素及各自轨道，如 Pd-d 与 C-p |

requests 是上述字典列表；atoms、orbitals 使用字符串，元素/轨道大小写由现有代码规范化。编号取目标 POSCAR，不沿用其他 run 的编号。

## 科研步骤及已有结果操作

固定 OPT → 复用兼容 Static 或按策略新建 Static → 收敛与 CHGCAR 归档 → 独立 DOS 输入 → 公共提交/等待 → VASPKIT 按请求提取 → 自动绘图。兼容复用要求来源 OPT 和结构哈希一致、输入文件哈希未变、ISPIN=2、LMAXMIX≥4、LCHARG=.TRUE.、本地 CHGCAR 非空，并实时核实远端正常结束与收敛。Static 与 DOS 各自保留独立 run、Job ID 和来源记录；中断恢复不得重复 qsub。保留现有科学参数和网格规则，不因绘图范围改 INCAR 的 EMIN/EMAX。

追加提取：优先 `vasp_extract_dos`；fallback 为 action=analysis、operation=extract_dos、stage=dos、明确 run_id，options 中放 requests。实际联网核实完成并追加批次，自动绘图，不提交 VASP。

仅重绘：优先 `vasp_analysis_plot_dos`，或：

```json
{"action":"analysis","operation":"plot_dos","project_id":"Pd","stage":"dos","run_id":"run-001","options":{"export_id":"115-selected-orbitals-C-p-Pd-d","plot_options":{"energy_range":[-3,3]}}}
```

export_id 必须来自真实查询结果，不能根据示例拼造。不要把 operation 的 plot_options 直接当 MCP 参数；原 MCP 使用 energy_range，见调用协议。

## 科学与绘图规则

保持已验证 E−Ef，不二次平移、平滑或任意截峰；默认近费米 −3～3 eV 并保留 full 图。文件名标注实际数据交集范围。自旋分别处理，不把 UP/DW 相加。s/p/d 求和不重复累计已有 p/d 总列，不加入 tot。115 保留现有曲线配色；数据缺列不冒充完整汇总，积分 DOS 作为数据保留。

数据在 `output/vaspkit/<批次>/`，图在 `output/plots/dos/<批次>/plot-NNN/`；PDOS 既有 orbitals、spd、spin-separated、data 分类继续保留。所有提取和重绘追加批次，不覆盖旧结果；绘图失败不重跑 DOS。

实现依据：`stages/dos.py`、`postprocess/{extractors/dos.py,plotters/plot_dos.py,analysis/dos.py}`。

