---
name: calculation-monitoring
description: 监控在跑的 VASP 计算：读实时状态、离子步与电子迭代，判收敛与终态，归档并巡检汇报。问"算完了吗"用本 Skill。
metadata: {"openclaw":{"os":["linux"]}}
---

# 计算监控与状态判读

ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。管**已经提交出去**的作业：读实时状态、读对计数器、
判终态、归档与汇报。分工：

- **提交**（建项目、plan/start、提交证据、续算继承）归 `workflow-execution`
- **工具选型与查询口径**归 workspace 的 `query` 与 `task-management`（本 Skill 不重复其工具表）
- **结构与结果诊断分层**归 workspace 的 `structure-result-diagnosis`
- **阶段科学规则**（真空、模板、三分支身份、COHP 原子对等）归对应阶段 Skill

判据字段含义与失败形态见 `workflow-execution` 的[证据契约](../workflow-execution/references/evidence-contract.md)；
**怎么读计数器、怎么判产物、怎么选工具**见[状态判读](references/status-judging.md)，第 1–4 步执行时读取。

## 步骤

1. **判据只用项目自己的实现，不手写 grep**：实时状态与计数器取自
   `core/query.py:get_run(refresh_remote=True)` → `remote/query_status.py`，
   入口是 MCP `vasp_project_query__vasp_query_run`（参数 `project_id`/`stage`/`run_id`/`component`/
   `refresh_remote=true`）或项目 CLI。读 `calculation`（`status`/`queue_state`/`normal_end`/`converged`/
   `verified`/`source`/`freshness`）与 `remote_snapshot`（`fatal`/`files`/`progress`）。
   `source:"remote"` + `verified:true` + `freshness:"current"` 才是实时；**不带** `refresh_remote`
   读的是本地记录（`source:"local_record"`、`verified:false`），不能据此回答"还在跑吗"。
   完成判据：给出 `status`/`queue_state`/`normal_end`/`converged`/`fatal` 五项及其来源标注，
   明确"实时"还是"历史"。

2. **队列工具失败≠没有作业**：`vasp_query_queue` 严格解析 `qstat -f` 长格式，不认时整体降级为
   `status:"unknown"` + `verified:false` + `queue_unavailable`。此时只能报**未知**。
   单作业是否在跑，回第 1 步用 `refresh_remote=true`。
   完成判据：队列查询为 unknown 时，报告里没有"没有运行任务"这类结论。

3. **读对计数器：区分离子步与电子迭代**：`remote_snapshot.progress` 给
   `completed_ionic_steps`（已完成的离子步数）、`ionic_step`（当前步）、`electronic_iteration`
   （当前步内的电子迭代）、`last_ionic_free_energy_ev`。**不要用 OSZICAR 的 `RMM:`/`DAV:` 行数
   当离子步数**——那是电子迭代，一个离子步内有多行，计数远大于离子步数。
   要交叉验证时：OUTCAR 的 `Iteration N( M )` **外层 N 是离子步号**、内层 M 是该步内的电子迭代；
   OUTCAR 里 `POSITION TOTAL-FORCE` 块数应等于离子步数。
   完成判据：离子步数有两个来源互证，或明确说明只有一个来源。

4. **判终态**：`normal_end` 与 `converged` **同时**为真才算成。达到 NSW 上限**不算**收敛；
   队列里消失是"待核实"，既非正常结束也非失败；`fatal` 为真按失败报。
   完成判据：正常结束/收敛/失败三项各自结论与依据，不合并成一句"已完成"。

   多分支阶段（chgdiff 的 combined/substrate/adsorbate）**逐分支判**：主身份是 `combined`，
   但合成差分电荷要三个分支的 CHGCAR 都在且非空（`postprocess/extractors/chgdiff.py` 逐个
   `test -s` 校验），任一分支未收敛，combined 就没有可合成的产物。报告时按分支分别给状态，
   不要只报 combined 就说这个阶段"还没好"。

   **bader/elf 不是独立 PBS 计算**，判终态不看队列、不等 Job ID：`run.json` 的 `status` 为
   `completed`（`job_id` 为 null 属正常）、`state.json` 里该阶段的业务步均 completed
   （bader 实测为 `bader`/`analysis`）、且 `output/analysis/analysis-NNN/` 已产出，三者齐了才算完。
   工具返回细节见[状态判读](references/status-judging.md)。

5. **产物存在性看文件清单，不从 INCAR 推断**：上游有没有 CHGCAR 等，看 `remote_snapshot.files`
   或 `vasp_check_results` 的清单，**不看 INCAR tag**——实测 `LCHARG` 未设的 run 照样写出
   271 MB 的 CHGCAR，按 tag 推断会得出"没有上游"的错误结论。读 INCAR 用 `core.incar.parse()`
   （剥掉 `#` 注释）：模板里的 `#MAGMOM = 72*0.0 1*2.0` 是**注释**不是生效设置，
   肉眼看原始文件会误判成"参数与原子数不匹配"。
   完成判据：产物/上游结论的依据是文件清单或 parse 结果，不是 INCAR 字面。

6. **终态后归档再汇报**：把远端 `OUTCAR`/`CONTCAR` 等收进 run 的 `output/`（`core.run.output_dir`），
   确认非空且归属本 run，再写结论。
   完成判据：`output/` 内产物非空；报告含 run 目录、Job ID、阶段、产物路径、未解决事项。

7. **统一无模型监控**：禁止另建 agentTurn/cron 周期巡检。所有阶段通过工作区 vasp_workflow.py 的 monitor action 绑定原聊天真实 session_key，每 60 秒只读更新卡片；start 时附 session_key 自动绑定。CHGDIFF 指定 combined，COHP 指定 01_singlepoint。COHP/Static→DOS 自动跟随记录的下游；整个 workflow 完成并核实终态后退出。工具不提交、不恢复、不取消计算。宿主未提供真实 session_key 时不能猜测或宣称已绑定。

8. **卡片计数只认归档结果**：卡片 plan 里"等待离子收敛 → 归档"这一项，只有**正常结束、离子收敛、
   且本地 OUTCAR/CONTCAR 均非空**才置 completed——提交完成不等于计算完成。巡检周期内即使不发消息，
   也要刷新卡片（只读刷新，不改计算）。卡片数值必须与第 3、6 步同源——照抄用户截图里的文字会把过期数值带进卡片。
   **保留既有卡片布局，只改明确写错的字段**（项目/组成标题、提交与巡检清单、单行当前状态、远端路径、
   原待办与原生步骤项都不要重排）：操作者明确要求过恢复原版卡片样式，重做布局超出授权，
   且手写整张卡片会丢掉原生步骤布局、核实时间与刷新周期，还会与巡检消息打架。
   完成判据：卡片计数与实际步骤一致；卡片数值与第 3、6 步的判读同源；布局未被重做。

   **发布机制统一**：所有阶段由 task-management 的 monitor 接口发布。不要用模型手写旧快照覆盖监控卡片。OPT 沿用原布局；其他阶段保留原 Markdown、plan 标签与备注，更新状态及核实时间。
   **计数以 plan 数组的 completed 条数为准**，不是渲染出来的标签文本：界面右上角"已完成 N 项，共 M 项"
   曾出现与 plan 数组不符（4 项 completed + 1 项 pending 却显示 5/5），原因是已安装 Control UI 的
   composer 把当前步序号当成了 completed 计数（该显示层问题已在本机安装包内修正，OpenClaw 升级可能覆盖）。
   看到计数与步骤对不上时，**先核 plan 数组的真实 completed 条数**，别据渲染文本改状态、
   也别为此重写已安装的 Control UI 资源——改安装包资源曾导致控制界面无法启动。
