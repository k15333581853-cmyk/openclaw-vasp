---
name: elf-electron-localization
description: 在本机 VASP 项目中从指定差分完整体系 ELFCAR 准备 ELF run，或对已有 ELF 使用 VESTA 原生二维切片渲染；不自动重新提交 VASP。
metadata: {"openclaw":{"os":["linux"]}}
---

# ELF 原生二维切片

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 目标与调用

用户要新 ELF 结果时，明确已收敛 `chgdiff/combined` 来源及完整 ELFCAR。用户仅重绘时，明确已有 elf run。

读取[调用协议](../../common/task-management/references/call-protocol.md)：

```json
{"action":"plan","project_id":"Pd","stage":"elf","source":{"stage":"chgdiff","component":"combined","run_id":"run-001"},"options":{}}
```

已授权复用并出图、计划通过后改为 start。流程核对远端来源、ELFCAR 大小和哈希，准备新 ELF run 并渲染；准备可能创建远端 ELF 目录，不是只读操作。它不提交新的 VASP 作业。

## 已有 ELF 重绘

优先工具 `vasp_analysis_plot_elf`，或配套脚本：

```json
{"action":"analysis","operation":"plot_elf","project_id":"Pd","stage":"elf","run_id":"run-001"}
```

缺 ELFCAR 停止，不自动重算或改 LELF 参数。若需要新的源计算，说明具体缺失并请求超出原任务的计算授权。

## 原生与版式规则

使用 VESTA 的 2D Data Display → Slice → Export Raster Image，不能以三维结构截图、等值面或自制热图代替。当前自动选片支持基本共面 (001)，非共面或其他晶面需求需明确现有能力限制。

右切片/左色标高度目标 0.93，接受 0.91–0.95；居中、保留白色间距，不拉伸网格凑比例。需要实际渲染测量，不把配置值当实测。VESTA 图形环境/控件缺失时报错，不换绘图方法冒充成功。

输入 `07_elf/<run>/input/ELFCAR`；图片 `output/vesta/ELF-2D[-N].png`；原生调用与布局记录在 `.run/logs/vesta/`。ELF 没有 OUTCAR 是正常情况，结果完成看原生导出和版式验收。

实现依据：`stages/elf.py`、`postprocess/plotters/elf.py`、VESTA 后端。

