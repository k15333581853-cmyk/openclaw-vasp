# 配套脚本 JSON 调用协议

入口为本 Skill 的 `scripts/vasp_workflow.py`，以项目根 `.venv/bin/python` 执行，从 stdin 读单个 JSON，对 stdout 返回 JSON。完整执行形态见[执行约定](../../project-provenance/references/execution-contract.md)。复用既有科学实现，任务控制新增持久防重与停止围栏；不是 MCP 服务，也不调用模型。

## 公共字段与动作

| action | 必需字段 | 可选字段 / 行为 |
|---|---|---|
| capabilities | 无 | 返回支持阶段、选项与动作，不联网、不写入 |
| plan | project_id、stage；新 OPT 为 cif 或 source_model，其他阶段为 source；OPT 续算为 continue_from | options；仅本地检查，不分配 run、不保证所有远端依赖可用 |
| start | 与 plan 相同 | 可选 repeat_token（明确重算的固定标识）、session_key（所有阶段持续更新原卡片）；相同请求返回已有 run，未知意图阻止重试 |
| stop_all | project_id | 持久禁止提交，停止关联调度、worker 和 PBS，逐项回执，保留数据 |
| enable | project_id | 用户明确重新开始后解锁；本动作不提交、不恢复取消 run、不重开调度 |
| monitor | project_id、stage=opt、run_id、session_key | interval_seconds 默认 60，范围 30–300；独立无模型只读进程更新原卡片 |
| status | project_id、stage、run_id | component；refresh_remote 布尔值默认 false |
| resume | project_id、stage、run_id | component；恢复明确已有 workflow，不重新准备 |
| cancel | project_id、stage、run_id | component；只取消选定 workflow 绑定任务，保留数据 |
| delete | project_id、stage、run_id（mode=purge 时改用 archive_id） | component；mode=archive（默认，可逆归档）或 purge（不可逆清除）；dry_run、force_results、stop_first 布尔值；confirm 为清除确认 token |
| query | kind | 按下表限定目标字段 |
| analysis | operation、project_id、stage、run_id | component、options；转交原受限 postprocess.operations.execute |

project_id 为真实项目名；stage 只用 opt/static/bader/chgdiff/dos/band/elf/cohp 短名。run_id、continue_from 必须为 run-001 格式。新目标 run 编号由底层分配，不接受自行指定。所有阶段仅支持同项目来源。

CHGDIFF 单 run 查询必须 component=combined/substrate/adsorbate；COHP 为 01_singlepoint/02_singlepoint/03_cohp。恢复/取消整个流程分别指定 combined、01_singlepoint。Bader/ELF 没有独立 PBS 作业，不能按 PBS 消失判定完成。

## 新流程来源和 options

source 格式为 `{"stage":"static","run_id":"run-001"}`，有分支时加 component；不接受其他项目、路径或任意 shell。

| stage | 来源 | options |
|---|---|---|
| opt | cif 为用户明确的绝对 CIF 路径 | 可选 no_vacuum 布尔值、system 单行标题；不开放自动 INCAR 修正开关 |
| opt 续算 | continue_from 为已正常结束但未收敛的 OPT run，不带 source/cif | 不接受额外选项，继承原输入 |
| static | opt | 空对象 |
| chgdiff | opt | 空对象；project.json 必须正确标明三体系身份 |
| dos | opt | 必需 requests；可选 energy_range、static_policy；自动执行 Static→DOS |
| band | static | 可选 energy_range |
| bader | chgdiff，component=combined | 可选 groups（null 或非空分组列表） |
| elf | chgdiff，component=combined | 空对象 |
| cohp | opt | 必需 pairs 字符串；emin/emax 默认沿用 -5/5 eV，用户要求时传入 |

energy_range 是两个递增有限数，单位 eV。DOS requests 与 Analysis MCP 的字典列表相同，例如：

plan 成功后，用原始请求仅将 action 改为 start。plan 返回的 options 是转交底层的规范化字段（可能含 source_run、plot_options 等），不是下一次请求的 options，不要把整个响应直接回传。

DOS 的 plan/start 使用已收敛 OPT 作为 source。该请求表示一次受保护的 Static→DOS 组合流程：同一 OPT 只有一个已收敛且兼容的 Static 时直接复用；没有时先新建 Static，收敛并归档 CHGCAR 后自动新建 DOS；多个候选时停止并要求明确选择。新建链的初始 target 是 Static run，其 workflow `start_dos` 步骤记录实际 DOS run；复用时初始 target 可直接是 DOS run。Static 未收敛、失败、停止或回执未知时不得启动 DOS。

`static_policy` 只接受 `reuse_or_create`（默认）和 `force_new`。普通“算 DOS”使用默认值；“重新算 DOS”使用默认值加本次固定 repeat_token；“重新算 Static 和 DOS”使用 force_new 加本次固定 repeat_token。

```json
[{"task":"115","selections":[{"atoms":"Pd","orbitals":"d"},{"atoms":"C","orbitals":"p"}]}]
```

111/113 不带分组；114 一组 atoms、无轨道；115 多组。脚本在分配 run 前调用原选择验证，再转换为公共 runner 所需序列，不改变实际 VASPKIT 提取算法。

所有 start 的防重键包含项目、阶段、固定来源及选项；同参数再触发返回已有 run，不代表重新提交。准备/启动中断产生未知意图时阻止重试，不自动清掉意图。明确重算才使用固定 repeat_token；同一次重算的重试不更换它。状态保存于 `~/.local/state/vasp-research-agent/task-control/`，按工作区隔离；不要删除这个目录来“修复”提交。

Bader 新流程在脚本中固定 source_run，创建原格式 run/workflow 并调用既有 runner.launch/actions，避免旧 runner.prepare 自动取最新。它不修改 Bader 数值代码；真实远端行为仍需单独验收。

## 查询 fallback

query/status 接受 detail（默认 false）、limit（默认 20，1–100）、offset（默认 0）。默认精简视图保留状态/身份/时间/警告，省略大段诊断与重复文件信息；detail=true 恢复完整诊断字段，但列表仍分页。pagination 按集合给 total、has_more、next_offset；不要将单页数量当总数，队列计数仍为全账号总数。状态中的产物数量不代替结果清单，需要路径用 kind=results。仅有这些查询动作接受展示参数，不将它们混入 start/options。

| kind | 字段 |
|---|---|
| projects | 不接受目标字段 |
| queue | 不接受目标字段，实时连接账号 PBS |
| runs | project_id；可选 stage/component |
| results | project_id、stage、run_id；必要 component |

单 run 状态使用 action=status。query/status 不写元数据或下载结果；查询响应沿用原 schema，可能没有顶层 status。实时核实看 refresh_status 和 calculation.freshness/verified。

## Analysis fallback 与 MCP 参数区别

优先发现原工具；没有 MCP 时可以用下表的 operation。以下 options 是配套脚本字段，不能原样嵌套进 MCP 调用。

| operation | stage / component | options | 对应 MCP |
|---|---|---|---|
| check_structure | 明确阶段/必要分支 | structure_role=input 或 relaxed | vasp_check_structure（role 为顶层参数） |
| check_results | 明确阶段/必要分支 | 空对象 | vasp_check_results |
| analyze_bader | bader | groups | vasp_analyze_bader（groups 顶层） |
| extract_dos | dos | requests | vasp_extract_dos（requests 顶层）；提取后自动出图 |
| extract_band | band | 空对象 | vasp_extract_band；返回新批次，不自动出图 |
| plot_dos | dos | export_id、可选 plot_options.energy_range | vasp_analysis_plot_dos（export_id、energy_range 顶层） |
| plot_band | band | export_id、可选 plot_options.energy_range | vasp_analysis_plot_band（export_id、energy_range 顶层） |
| plot_cohp | cohp / 03_cohp | 空对象 | vasp_analysis_plot_cohp |
| plot_elf | elf | 空对象 | vasp_analysis_plot_elf |
| plot_chgdiff | chgdiff / combined | 空对象 | vasp_analysis_plot_chgdiff |

analysis 复用既有锁、身份、路径、已知活动任务和实际提取前远端完成校验。直接调用受限业务实现不要求独立终端 Agent 的模型 Key 或 CLI 开关；仍需要用户授权与业务依赖，不能借 fallback 绕过宿主禁用的操作。

## 受控删除（2026-11-03 用户确认）

删除计算 run 只有一个入口：本 JSON 入口的 `delete` 动作。不得手写 shell、Python、`rm -rf` 或直接 ssh 删远端目录。

删除单位只有一个 run-NNN 目录：`04_chgdiff`、`08_cohp` 需另给 component。阶段目录、项目目录、`00_models/`、`.run/` 管理记录一律不删；模型删除归建模那条线，本入口不碰。

| 字段 | 必需 | 说明 |
|---|---|---|
| project_id | 是 | 真实项目名 |
| stage | 是（mode=archive） | opt/static/bader/chgdiff/dos/band/elf/cohp |
| run_id | 是（mode=archive） | run-001 格式 |
| component | 分支阶段必需 | chgdiff：combined/substrate/adsorbate；cohp：01_singlepoint/02_singlepoint/03_cohp |
| mode | 否 | archive（默认，可逆）/ purge（不可逆清除） |
| archive_id | mode=purge 必需 | 归档目录名，来自上一步归档回执 |
| dry_run | 否 | 只出清单和 token，不动任何文件 |
| confirm | mode=purge 必需 | 上一次 dry_run 返回的 token；与当前内容绑定，内容变了就拒绝 |
| force_results | 否 | 该 run 已有有效结果时，确认后带 true 才继续 |
| stop_first | 否 | 本地后台流程还在跑时，先由本入口停掉再删 |

默认动作是归档：本地与远端同步移动到项目 `99_archive/<阶段>[-component]-run-NNN-<时间戳>/`，数据仍是同一份，可移回原位。归档区永不自动清，只手动 purge。

动手前固定核实五项，任一项不通过就拒绝执行且一个字节都不删：远端 PBS 队列里是否还有该目录的任务；该目录下是否有裸进程（qstat 只管 PBS 作业）；目录是否仍在被写入；是否被其他 run 作为上游依赖（删上游会断下游）；是否已有有效结果（OUTCAR/CHGCAR/WAVECAR 等非空）。远端动作执行前会再核一次队列与裸进程，避免检查与执行之间的竞态。

回执字段：`status`（planned/archived/purged/blocked/partial）、`checks`（五项核实证据）、`inventory`（文件数、字节数、清单）、`token`、`archive_id`、`archived_to`、`record`（项目级 `.run/logs/deletions.jsonl`）、`blocked_reason`、`warnings`。blocked 表示未删除，partial 表示远端已处理而本地未处理。

## 回执与可恢复性

- status=planned：本地计划；remote_verified=false、run_allocated=false。
- status=started：已准备并尝试启动后台，target 含实际 run。Job ID 可能尚未产生，之后 status 查询。
- status=resumed：调用原 launch；读取 workflow 判断是仍运行、重新启动还是已完成。
- status=already_completed：原 workflow 已完成，恢复/取消请求均不再操作任务。
- status=cancelled：取消调用返回；jobs 中未提交/队列无匹配可能为 cancelled=false，不代表删除数据。发生异常时按部分失败处理。
- Analysis 成功为 completed，但结构合格还看 checks_passed，科学质量另判断。
- status=failed 或异常回执：写入可能已部分发生；先查 run 和提交记录。脚本不返回原始控制台全文，已有业务和 worker 日志仍归原位置。

当前不提供单独 prepare、提交既有 prepared run、任意同步文件、任意路径或 shell。旧底层已有 collect 会跳过非空本地文件，不能承诺强制刷新。没有 workflow 的历史 run 只可查询及使用已有结果接口，不自动推造恢复记录。

所有 start 可附真实 session_key 自动绑定原卡片；monitor 支持全部阶段，分支阶段另传 component。COHP 绑定 01_singlepoint，CHGDIFF 绑定 combined；监控只读，不推动计算。

## 已有模型来源（2026-11-02）

`resolve_model` 接受 name 或 structure_id，可选 run_id；只读查询 workspaces/00_models。唯一匹配返回 resolved、source_model 和 suggested_project_id；多个返回 needs_selection，零个 not_found，不默认最新。name 精确匹配但忽略大小写。

新 OPT 的 plan/start 可用 `source_model={"structure_id":"本轮真实编号","poscar_sha256":"本轮真实哈希"}` 替代 cif。禁止同时传 cif/continue_from/no_vacuum；其余阶段拒绝 source_model。源结构在计划及准备前重验，原 POSCAR 按字节复制，run 记录 source_model；00_models 不作为计算项目。此接口不修改科学模板或解除停止锁；飞书走既有提案/确认流程，计划回执中的 source 展示模型身份与哈希。
