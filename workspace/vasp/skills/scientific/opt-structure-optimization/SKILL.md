---
name: opt-structure-optimization
description: 在本机 VASP 项目中从明确 CIF 或已建模型启动 OPT 结构优化，查询优化进度、恢复原流程，或从正常结束但未收敛的末态新建续算。纯理论与结构建模请求不适用。
metadata: {"openclaw":{"os":["linux"]}}
---

# OPT 结构优化

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../../common/project-provenance/references/execution-contract.md)。用中文面向初学者报告；由 OpenClaw 当前模型执行，不另启动独立模型 Agent。

## 目标与调用

需要明确项目名，以及用户选定的 CIF 绝对路径或已有模型来源。用户说“对 Cu-demo 做 opt”等自然语言时，按下述已有模型流程解析，不要求用户提供路径、复制文件或操作菜单。真空设置沿用当前规则；只有用户要求时才传 `no_vacuum`。不自动应用 INCAR 修正建议，不替换模板或改变精度。

读取[调用协议](../../common/task-management/references/call-protocol.md)。通过执行约定中的配套脚本发送 JSON；先 `plan` 检查，再在用户已授权优化的范围内 `start` 一次，不让用户操作 CLI 菜单。

```json
{"action":"plan","project_id":"Pd","stage":"opt","cif":"/absolute/path/model.cif","options":{}}
```

路径、项目必须换为用户真实目标；示例不是授权。计划通过后同一请求仅把 action 改为 start。当前项目目录与源结构不匹配时停止，不能自动转到另一个项目。

## 从已有建模结果计算

用户指定已有模型名时，先通过同一 JSON 入口执行：

```json
{"action":"resolve_model","name":"Cu-demo"}
```

仅精确名称匹配（忽略大小写），不按元素猜模型，不默认最新版本。`resolved` 返回唯一模型的 `source_model`（structure_id + poscar_sha256）和 suggested_project_id。未指定项目名时可使用该模型材料名作为同名计算项目；已有项目必须通过组成和停止锁检查。`needs_selection` 时展示候选 name/run_id/structure_id，让用户选择一个；之后用明确 structure_id 或 name + run_id 再解析。`not_found` 报缺失，不从历史/归档恢复或自动建模。

```json
{"action":"plan","project_id":"Cu-demo","stage":"opt","source_model":{"structure_id":"替换为本轮解析返回的编号","poscar_sha256":"替换为本轮解析返回的哈希"},"options":{}}
```

本轮返回的身份与哈希原样传入，不使用示例值。plan/start 均重新校验，固定模型版本、POSCAR 和哈希；模型 OPT 不同时传 cif、continue_from 或 no_vacuum。计算输入 POSCAR 按字节复制，保留晶胞、坐标、元素顺序和约束；不经过 CIF 再转换，不自动改真空。模板、POTCAR、PBS、监控复用现有流程；源 CIF 仅用于原有项目元数据。模型目录只读，计算项目归 workspaces/<项目>/01_opt/run-NNN，source_model 写入 run 元数据。

用户授权优化后走现有 start；飞书仍必须 feishu_propose → 本人确认编号 → feishu_confirm，不绕过确认。仅讨论/开发此功能不授权真实提交。Static、DOS、Band 等后续计算使用本项目已明确的计算 run 作为来源；新模型未有所需收敛上游时明确说明，不能拿模型代替收敛结果或擅自补跑。DOS 仍以 stage=dos 进入 Static→DOS 组合流程。

## 科研步骤

1. CIF 来源：ASE 解析并按既有规则处理结构/真空；模型来源：校验并原样复制选定模型 POSCAR。
2. 复用 OPT 模板及对应 POTCAR，核对元素顺序和输入完整性。
3. 公共工作流准备新 run、上传、提交 PBS、等待正常结束及离子收敛。
4. 归档 OUTCAR、CONTCAR。OPT 不需要出图。

`started` 只代表启动流程。用户要求持续跟踪时，在 start 中传原聊天 session_key，或用任务管理 monitor 绑定返回的 run；默认 60 秒只读刷新原卡片，不建立带 start 的周期任务。后续用返回 run_id 查询本地 workflow，必要时实时刷新远端；按[任务管理](../../common/task-management/SKILL.md)处理恢复和取消。

## 两种继续方式

- 网络或后处理中断：对明确有 workflow 的原 run 使用 resume，保留来源及 Job ID。
- 正常结束但未达到离子收敛：使用下面请求创建新 run；这不是原 run 重提。继承原 INCAR/KPOINTS/POTCAR/PBS 的计算设置，仅用 CONTCAR 作为新 POSCAR。

```json
{"action":"plan","project_id":"Pd","stage":"opt","continue_from":"run-001"}
```

来源必须正常结束、未收敛且不再活动；底层继续核对实际输入和末态哈希。达到 NSW 上限不等于收敛，不自动修改 NSW、POTIM、KPAR 或放宽精度。

## 完成与产物

核实正常退出与离子收敛，分别说明 workflow 状态；检查 `01_opt/<run>/output/{OUTCAR,CONTCAR}` 非空。失败保留 run 和日志，不重复 start。CIF 转换能力不等于已实现超胞、表面或吸附位点自动建模。

实现依据：`linux/vasp/stages/{opt,opt_continue}.py`、`remote/workflow_runner.py`。

