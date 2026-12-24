---
name: workflow-execution
description: 提交 VASP 阶段计算并核实证据：建项目、plan/start/status 链，区分 started 与已提交，确认 Job ID 与收敛产物。
metadata: {"openclaw":{"os":["linux"]}}
---

# 阶段工作流提交与证据核实

ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。入口是配套脚本
`skills/common/task-management/scripts/vasp_workflow.py`——用 ROOT 的 `.venv/bin/python` 执行，
stdin 收**一个** JSON 对象，stdout 回 JSON。字段语义、回执含义与失败特征见
[证据契约](references/evidence-contract.md)，在第 2、4、5 步核对时读取。

分工：阶段科学规则归对应阶段 Skill（如 `opt-structure-optimization` 管 OPT 的真空/模板/续算语义）；
本 Skill 只管**怎么把流程跑起来、怎么证明它真的提交了、真的收敛了**。连接与环境就绪分别归
`server-connection-setup`、`research-env-check`，不在此重复。

计算请求不得修改 `linux/`、`skills/`、模板或测试来改变科研实现。只通过工作区的
`vasp_workflow.py` 入口执行；DOS 请求必须先读 `dos-density-of-states`，并以 `stage=dos`
进入受保护的 Static→DOS 组合流程，禁止改写成独立 Static。项目停止后不得调用内部模块、
旧 CLI 或 shell 解除围栏；模型入口不提供 enable，必须由用户在真实交互终端手动开放。

## 步骤

1. **固定范围与入口**：先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt` 与
   `skills/common/project-provenance/references/execution-contract.md`；阶段规则读对应阶段 Skill。
   写操作只有"新建项目骨架"与"提交一个阶段"；每次计算一个独立 run，不覆盖旧 run。
   完成判据：入口脚本路径与阶段 Skill 已确认；本轮提交目标唯一明确（项目名 + 阶段 + 来源 run）。

2. **建项目（plan 的隐藏前置）**：`plan`/`start` 都要读 `workspaces/<project_id>/project.json`。
   缺它时 plan 报 `FileNotFoundError: 找不到项目: .../project.json`。
   **最易踩的坑**：自己先 `mkdir workspaces/<pid>/00_source` 把 CIF 放进去，反而让 plan 失败——
   `validate_start` 见项目目录存在就走"已存在项目"分支去读 `project.json`，而此时它还没被写出来。
   （项目目录**完全不存在**时 plan 反而能过，因为 `start` 内部会自己建项目；但那样绕过了元素一致性检查。）
   正确做法是用代码建项目——它会一并把 CIF 复制进 `00_source/`、写出通过 `project.validate()` 的 `project.json`：
   ```bash
   cd /home/YOUR_USER/.openclaw/workspace/vasp/linux && /home/YOUR_USER/.openclaw/workspace/vasp/.venv/bin/python -c "
   import sys; sys.path[:0]=['/home/YOUR_USER/.openclaw/workspace/vasp/linux','/home/YOUR_USER/.openclaw/workspace/vasp/linux/vasp']
   from pathlib import Path
   from core.project import ensure_project
   root,data=ensure_project('<project_id>', source_cif=Path('<绝对 CIF 路径>'))
   print(root); print(data['remote_base']); print(data['remote_root'])
   "
   ```
   已存在的 `project.json` 不被覆盖，只补缺字段。元素清单与既有项目不一致时抛 `FileExistsError`，
   按提示改用匹配的项目名，**不要**绕过或改写既有项目。
   坑：`ensure_project` 在 `project.json` 缺 `substrate_elements`/`adsorbate_elements` 时会**按元素个数
   静默推导**——个数最多的当基底、最少的当吸附物（实测 C72Ru → substrate=[C]、adsorbate=[Ru]）。
   这个划分直接决定 chgdiff 的三分支身份（`core/project.py` 用它选 `derive_subset` 的元素），
   推导结果不一定等于操作者心里的三体系（如取代掺杂的原子是面内取代而非上吸附）。
   跑 chgdiff 前先核对 `project.json` 里这两个字段与真实体系一致；不一致由操作者改，Agent 不自行改配置。
   完成判据：`workspaces/<pid>/project.json` 存在且 `project.validate()` 通过；`remote_root` 已打印确认。

3. **plan → start**：同一请求只改 `action`。plan 是纯本地检查（`remote_verified=false`、
   `run_allocated=false`），不分配 run、不写远端；start 才准备新 run 并提交。
   ```bash
   cd /home/YOUR_USER/.openclaw/workspace/vasp && /home/YOUR_USER/.openclaw/workspace/vasp/.venv/bin/python \
     /home/YOUR_USER/.openclaw/workspace/vasp/skills/common/task-management/scripts/vasp_workflow.py <<'VASP_REQUEST'
   {"action":"plan","project_id":"<pid>","stage":"<stage>","source":{"stage":"<stage>","run_id":"run-NNN"},"options":{}}
   VASP_REQUEST
   ```
   start 的回执是 `status: "started"`，**只代表后台流程已拉起**，不代表已提交、更不代表算完。
   完成判据：plan 返回 `status: "planned"`；start 返回 `status: "started"` 且给出 `target.run_id`。

   坑：**上游阶段没跑过，下游阶段 plan 直接报"run 不存在"。** 阶段链是
   `opt → static → dos/band`、`opt → chgdiff → bader/elf`；`dos` 的 source 写 `{"stage":"static",
   "run_id":"run-001"}` 时，若 `02_static/run-001` 不存在，plan 返回
   `status:"failed"` + `FileNotFoundError: run 不存在：.../02_static/run-001`。
   这不是脚本坏了，是**上游缺失**——按 `SOURCES` 表先提交上游阶段（上游的 source 又指向再上游），
   不要绕开上游改用别的来源。上游阶段本身要单独 plan/start，不在本阶段的授权范围内。
   提交前先确认上游 run 目录存在（`ls workspaces/<pid>/<上游阶段目录>/`），
   免得把"缺上游"误当成"本阶段参数不对"反复重调。

4. **核实提交证据（started ≠ submitted）**：提交证据在 run 自己的记录里，不在 start 的回执里：
   - `workspaces/<pid>/<阶段目录>/run-NNN/.run/run.json` → `job_id` 非空、`remote_directory` 非空、
     `status: "submitted"`
   - `.../.run/logs/workflow/state.json` → `steps.submit.status == "completed"`、
     `steps.submit.result.job_id`；同文件另有 `status`/`current_step`/`pid`/`process_token`
     （路径 = `core/workflow.path()` = `core/run.log_dir(folder)/'workflow/state.json'`）
   - `state.json` 的 `pid` 是后台 worker（`linux/vasp/remote/workflow_runner.py <run 目录>`），
     `ps -p <pid>` 看它是否还活着，日志在同目录 `worker.log`
   start 本身要等准备阶段（CIF→POSCAR、模板复制、经 SSH 取 POTCAR、上传），实测数分钟；
   回执打印后 worker 仍在跑，属正常。
   完成判据：`run.json` 有 `job_id`，或 `state.json` 的 submit 步为 completed。两者都还没有就继续等，**不要重复 start**。
   分支阶段例外：**chgdiff 三个分支各提交一个作业、各有自己的 `run.json`（`job_id` 不同），
   但只有主身份 `combined` 有 `state.json`**——`substrate`/`adsorbate` 目录下没有 workflow 记录。
   核验三个分支的提交证据要逐个读各自的 `run.json`，不要只在 `combined` 下找。
   坑：**PBS 队列里的任务名不是可靠的 run 标识。** `stages/opt.py` 没有 `pbs_name` 实现，
   OPT 作业在队列里显示的是模板硬编码的 `vasp-test`；其余阶段各有命名实现
   （static/dos 用 `PBS_NAME_TEMPLATE_DEFAULT`，bader/band/cohp 各自拼串），
   chgdiff 的名字由 `core/project.py` 把 `project_id` 去掉横线再拼 `-chgdiff-{component}`。
   认领作业靠 **workdir**，不靠任务名——`remote/query_status.py` 就是按 workdir 匹配 `qstat -f` 的。

5. **输入级缺陷要在算完前定夺**：start 的标准输出带一份 VASP 参数分析报告（P0/P1/P2）。
   非交互模式**不自动改 INCAR**，报告里的建议要人来定。
   决策规则：**OPT 续算（`continue_from`）原样继承原 run 的 `INCAR`/`KPOINTS`/`POTCAR`/`runvasp.pbs`**，
   只把上一轮 CONTCAR 当作新 POSCAR（`stages/opt_continue.py`）。所以 INCAR 级别的缺陷
   **续算也修不好**，只能新建 run 改 INCAR 重跑。是否为此放弃已跑的机时由操作者定，
   Agent 不自行中止或改参数。
   完成判据：报告里每个 P0/P1 项都有明确去留结论。
   坑：**不要从 INCAR 的 tag 推断产物是否存在。** 实测 `LCHARG` 未设的 run 照样写出 271 MB 的
   CHGCAR（VASP 在这些条件下的默认行为与"没设就不写"不同）。据此推断"没有 CHGCAR → 下游无上游"
   会得出错误结论并可能误中止重跑。**先看远端文件清单**（`remote_snapshot.files` 或
   `vasp_check_results`）再判断上游是否缺失。

6. **提交后状态判读转 `calculation-monitoring`**：实时状态、收敛判据、计数器、终态归档与巡检
   归那个 Skill（它给出权威工具、来源标注与 `verified` 标记）。本步骤只做**提交侧 vs 远端侧**的对照：
   `run.json` 的 `job_id`/`status` 是提交记录，`{"action":"status",...,"refresh_remote":true}`
   或 MCP `vasp_query_run(refresh_remote=true)` 是远端实况——两者**新鲜度不同**，不要混用。
   完成判据：给出"提交记录"与"远端实况"各自的结论与依据。

7. **汇总**：报告实际 run 目录、Job ID、当前阶段、产物路径与未解决事项；明写"已核实"与"未知"。
   结论可落当日 `memory/YYYY-MM-DD.md`，按"已验证事实 / 待核实问题"分两节，**不记凭据值**。
   完成判据：含 run/Job ID/收敛/产物/未决项；本轮无重复提交。

提交 start 时附宿主提供的真实 session_key，以自动启用全部阶段的每 60 秒无模型卡片更新；禁止额外创建模型 cron 巡检。详见工作区 task-management Skill。
