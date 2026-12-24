---
name: band-structure
description: 在本机 VASP 项目中从指定 Static run 执行 Band 能带流程，追加 VASPKIT 211 提取，或对明确导出批次调整能量范围重绘。
metadata: {"openclaw":{"os":["linux"]}}
---

# Band 能带

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 目标与新计算

明确项目、已收敛 Static run；读取[调用协议](../../common/task-management/references/call-protocol.md)：

```json
{"action":"plan","project_id":"Pd","stage":"band","source":{"stage":"static","run_id":"run-001"},"options":{"energy_range":[-3,3]}}
```

已授权且计划通过后改为 start。固定源 POSCAR、POTCAR、CHGCAR，VASPKIT 302 生成并核验 KPATH。遵守现有 NCORE=8、去除冲突 NPAR 等阶段逻辑，不能因出图改 NBANDS 或科学参数。

执行链：准备新 Band run → 提交并等待正常完成 → VASPKIT 211 → 原生数据绘图。不能假定高对称点由模型自由编造。

## 已有结果

- 只重绘：明确 run_id 和已有 export_id，调用 `vasp_analysis_plot_band`。
- 新提取：调用 `vasp_extract_band`，它只提取不自动绘图；读取返回批次名称，再显式调用绘图。
- 不把两种操作变为重新提交 VASP。

本地 fallback 的重绘示例：

```json
{"action":"analysis","operation":"plot_band","project_id":"Pd","stage":"band","run_id":"run-001","options":{"export_id":"211-band","plot_options":{"energy_range":[-5,5]}}}
```

追加提取使用 operation=extract_band，options 为空。示例批次与能量范围要匹配用户请求，不能自动选最新。

## 规则与验收

保持数据已确认的 E−Ef、KLABELS 和原生 UP/DW；当前分别出图，不能声称支持自动叠加。非自旋数据单独识别，不默认归为下自旋。不插值、不二次平移费米能级。默认显示 −3～3 eV，用户指定时用实际范围。

数据在 `06_band/<run>/output/vaspkit/<211批次>/`；图片在 `output/plots/band/<批次>/plot-NNN/REFORMATTED_BAND_UP.png`、DW 图（数据支持时）。检查图、批次和日志，保持旧图。仅图失败时重绘，不重算或重复提取。

实现依据：`stages/band.py`、`postprocess/extractors/band.py`、`postprocess/plotters/plot_band.py`。

