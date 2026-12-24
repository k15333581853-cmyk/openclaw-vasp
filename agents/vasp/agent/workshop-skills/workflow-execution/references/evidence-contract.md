# 工作流证据契约

ROOT `/home/YOUR_USER/.openclaw/workspace/vasp`。权威来源是代码，不是本文件；本文件记录"回执字段怎么读、
失败长什么样、该看哪个证据"。变动后按 `skills/common/task-management/scripts/vasp_workflow.py`、
`linux/vasp/core/{project,workflow,run}.py`、`linux/vasp/remote/workflow_runner.py` 重新核对。

## 阶段与来源（`vasp_workflow.py` 的 `SOURCES` / `OPTIONS`）

| stage | 必需来源 | component | 可用 options |
|---|---|---|---|
| `opt` | 明确的 CIF 绝对路径（或 `continue_from`） | — | `no_vacuum`(bool)、`system`(单行字符串) |
| `static` | `opt` | — | 无 |
| `chgdiff` | `opt` | — | 无 |
| `dos` | `static` | — | `requests`(必需)、`energy_range` |
| `band` | `static` | — | `energy_range` |
| `bader` | `chgdiff` | `combined` | `groups` |
| `elf` | `chgdiff` | `combined` | 无 |
| `cohp` | `opt` | — | `pairs`(必需)、`emin`、`emax` |

来源只接受同项目：`source` = `{"stage":..,"run_id":"run-NNN"}`，有分支的加 `component`。
`run_id` 必须是 `run-001` 形式（脚本按 `run-NNN` 校验），新 run 编号由底层分配，不接受自行指定。

## 回执语义

| action | 关键字段 | 含义 |
|---|---|---|
| `capabilities` | `stages`/`actions`/`options` | 静态能力表；`calculation_mcp:false` 表示没有计算管理 MCP |
| `plan` | `status:"planned"`、`remote_verified:false`、`run_allocated:false` | **纯本地检查**。未分配 run、未写远端、未核对远端 |
| `start` | `status:"started"`、`target.run_id`、`workflow`、`warnings` | **后台流程已拉起**。不等于已提交，不等于算完。回执自带警告"Job ID 可能稍后才生成" |
| `status` | `calculation`、`refresh_status` | `refresh_remote:true` 才实时重查远端；否则读缓存状态 |
| `query` | kind=projects/runs/results/queue | 只读；`queue` 实时连账号 PBS |
| `analysis` | `completed` + `checks_passed` | completed 只表示操作完成，结构合格另看 `checks_passed`，科学质量另行判断 |

## 提交证据：started ≠ submitted

start 的回执里没有 Job ID 是正常的。要证明"已提交"，看 run 自己的记录：

| 证据 | 路径 | 判据 |
|---|---|---|
| run 清单 | `<run>/.run/run.json` | `job_id` 非空、`remote_directory` 非空、`status:"submitted"` |
| 工作流状态 | `<run>/.run/logs/workflow/state.json` | `steps.submit.status == "completed"`、`steps.submit.result.job_id` |
| worker 存活 | 同上文件的 `pid` | `ps -p <pid>`；命令行为 `linux/vasp/remote/workflow_runner.py <run 目录>` |
| worker 日志 | `<run>/.run/logs/workflow/worker.log` | 空文件不代表没跑，输出可能尚未 flush |

`state.json` 路径由 `core/workflow.path(folder)` = `core/run.log_dir(folder)/'workflow/state.json'` 决定；
`run.log_dir` = `<run>/.run/logs`，`run.input_dir` = `<run>/input`，`run.output_dir` = `<run>/output`。

提交步骤自身是防重的：远端先查同一 workdir 是否已有 PBS 任务或提交痕迹，命中就返回 `mode:"recovered"`
而不是重新 `qsub`；状态不明时抛错并保留现场，不会盲目重发。

## 失败特征 → 成因 → 处置

| 现象 | 成因 | 处置 |
|---|---|---|
| `FileNotFoundError: 找不到项目: .../project.json` | 项目目录存在但 `project.json` 缺失（常见于自己先 `mkdir` 了 `00_source` 放 CIF） | 用 `core.project.ensure_project(project_id, source_cif=...)` 建项目，再 plan |
| `FileNotFoundError: run 不存在：.../<阶段目录>/run-NNN` | **上游阶段还没跑过**，不是本阶段参数问题 | 按 `SOURCES` 表先 plan/start 上游阶段（上游的 source 又指向上上游）；不要绕开上游改用别的来源 |
| `FileExistsError: 项目 'X' 元素是 ... 和当前 CIF 的 ... 不一致` | CIF 元素组成与既有项目不符 | 按提示改用匹配的项目名；不覆盖既有项目 |
| `ValueError: 源 CIF 元素组成与既有项目不一致` | 脚本侧同一道检查 | 同上 |
| `ValueError: 必须明确源 CIF 的绝对路径` / `源 CIF 不存在、为空或扩展名错误` | CIF 字段不合规 | 给绝对路径、非空、`.cif` 后缀 |
| `ValueError: 源未实时核实为所需状态` | `refresh_remote` 下来源的收敛/正常结束状态不符 | 先查来源 run 真实状态，不强推 |
| `RuntimeError: 计算已退出但未达到收敛，禁止自动推进` | 远端正常结束但未达离子收敛 | 走 `continue_from` 新建续算 run，或按新输入重算 |
| `RuntimeError: 计算报告致命错误，必须检查输入` | OUTCAR/vasprun 有致命错误标记 | 查输入；重算须新建 run |
| `RuntimeError: 任务不在队列且未正常结束` | 任务既不在队列也没正常结束 | 保留结果，查 PBS 历史；不自动重提 |
| `RuntimeError: 该 run 正在被其他流程操作` | 同一 run 有 workflow 锁 | 先看进度，不并发操作 |
| `status:"unknown"` + `queue_unavailable` | 队列查询失败 | **未知 ≠ 没有作业**；不据此回答"没有任务" |
| 传输层 timeout / bundle `not connected` | MCP 传输抖动 | 原样重试同一调用一次再下结论 |

## 收敛判定

远端只读快照 `remote.workflow_jobs.inspect(remote, stage)` 返回
`{active, normal_end, converged, fatal, remote}`：

- `normal_end` —— OUTCAR 尾部有 `General timing and accounting`
- `converged` —— 优化阶段看 `reached required accuracy`；其他阶段看 `aborting loop because EDIFF is reached`
  （band 阶段以 `normal_end` 为准）
- `fatal` —— vasp.out/batch.err 命中 `VERY BAD NEWS`、ZBRENT fatal、BRMIX very serious、segfault、MPI_ABORT

判定规则：**正常结束 + 收敛**才算成。达到 NSW 上限是"没收敛"；队列里消失是"待核实"，
既不是正常结束也不是失败——`wait()` 在连续 4 次查询既不见任务又无正常结束时才判失败。

`inspect` 查的是**远端服务器上的真实文件**，不是本地缓存；`status` 不带 `refresh_remote` 时读的是本地记录。

## 续算继承表（OPT `continue_from`）

`stages/opt_continue.py` 从源 run 的 `input/` 原样复制，只换 POSCAR：

| 文件 | 续算时 |
|---|---|
| `INCAR` | **原样继承**（不修正、不改精度） |
| `KPOINTS` | 原样继承 |
| `POTCAR` | 原样继承 |
| `runvasp.pbs` | 原样继承（只按需改任务名） |
| `POSCAR` | 换成源 run 的 `output/CONTCAR` |

推论（用于决策，不是猜测）：INCAR 级别的缺陷在续算里**无法修复**。
典型：`KPAR` 与 k 点网格不整除 → 每步都慢；`ENCUT` 低于 POTCAR 的 ENMAX×1.3 → 精度偏松。
两者都要**新建 run 改 INCAR** 才能改，续算只会把同一份 INCAR 再跑一遍。

坑：**"某 tag 没设 → 某产物不会有"这个推断不成立。** 实测 `LCHARG` 未设的 run 照样写出
271,809,829 字节的 CHGCAR。所以"LCHARG 未设 → 后续 DOS/差分/Bader 没有上游"不能作为结论——
判断上游是否缺失要**看远端文件清单**（`remote_snapshot.files`、`vasp_check_results`），
不要拿 INCAR tag 当证据。同理，续算"继承原 INCAR"这条仍然成立，只是别拿它推出产物缺失。

读 INCAR 用 `core.incar.parse()`（剥 `#` 注释）；模板里的 `#MAGMOM = 72*0.0 1*2.0` 是注释，
不是生效设置。肉眼读原始文件会误判"参数不匹配"。

续算的来源条件是"正常结束但未收敛，且不再活动"；`validate_start` 在 `refresh_remote` 下会实时核验
`normal_end` 与 `converged` 是否确为所需状态，不符就拒绝准备、不自动重算。

## 报告纪律

- "started" 只说流程已启动；"submitted" 要有 `job_id`；"completed" 要有正常结束 + 收敛。
- 退出码 0 或工具调用完成，不单独证明科学操作成功。
- 计划（plan）阶段一律标 `remote_verified=false`；缓存状态标 `historical`；实时查询失败标 `unknown`。
- 产物只在本次产物存在、非空、归属正确时交付。
