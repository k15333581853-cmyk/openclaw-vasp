# 任务控制与卡片更新修复

日期：2026-10-26。针对相同 Static 来源反复提交 DOS、删除巡检未取消 PBS、卡片依赖十几分钟模型巡检的问题。科研算法、模板、INCAR 和图像规则不变；本次不修改 OpenClaw 前端资源。

## 提交与停止

`core/task_control.py` 按工作区绝对路径隔离项目控制状态，存于 `~/.local/state/vasp-research-agent/task-control/`。项目级文件锁串行化创建、提交和停止围栏；指纹包含阶段、固定来源和规范化选项，CIF 按内容哈希。首次准备前保存意图，成功后绑定实际 run；再次触发返回已有 run。已有历史 workflow 也参与匹配。未知意图、缺失 run 或已取消目标不会自动重提。不要删除意图记录来重试。

明确要求同条件重算时使用固定 `repeat_token`；同一次重算的重试必须复用该标识，不能随机换值。它是操作标识，不是授权验证系统，模型不能自行创建它来绕过防重。

`workflow_runner.start`、Skill 的固定 Bader 适配、`workflow_jobs.submit`、COHP 专用提交以及托管 run 的旧 vasp_new 入口使用相同围栏。旧差分嵌套布局不再走直接 qsub，需要使用标准 input/run 元数据布局。任意 SSH/shell 手工 qsub 不属于本项目接口，不能声称这些控制能拦住任意外部命令；Skill 禁止借此绕过。

Skill JSON：

```json
{"action":"stop_all","project_id":"实际项目"}
```

先持久停止新提交，再检查并禁用明确绑定该项目的 VASP 自动化（列表必须先读取，不改无关心跳/记忆任务），停止记录中的工作进程、取消各分支实际 PBS 作业，保留数据。取消前核对 Job ID/工作目录，qdel 后再次查询，仍存在或查询失败则报告失败，不冒称停止成功。每个失败单独列出，其他目标继续处理；成功取消的回执保存于该 run `.run/logs/cancellation/`。缺少身份或目录的目标明确失败，不猜测远端路径。

单 run `cancel` 写入 `.run/stop.json`，阻止再次提交/恢复该 run。`stop_all` 的项目围栏在进程重启后仍有效。模型 JSON 入口不提供 `enable`；重新开放只能由用户在真实交互终端运行 `linux/bin/vasp-enable-project <项目名>` 并输入项目名确认。开放本身不提交、不重开自动化，也不恢复已取消 run。多项目全部停止需枚举真实项目并逐项执行。

当前 Example-Material 已保存停止围栏；本次未提交、恢复或取消真实 PBS 作业。

## 卡片

`remote/card_monitor.py` 使用现有查询实现与 Gateway progressCard RPC，不启动模型、不读取聊天历史、不执行提交或推进下一阶段。默认 60 秒，支持 30–300 秒；正常显示延迟为一个周期加查询/发布耗时。网络失败显示未知，恢复后继续核实。收敛与归档分别呈现，归档完成后退出；失败/取消退出，卡片已切换目标则停止覆盖。保留原标题、清单、状态行和五项 plan 样式。

## Static → DOS 组合流程

新 DOS 计算以明确、已实时核实收敛的 OPT run 为来源。`start_dos_chain` 先查找来源恰好为该 OPT、实时正常结束并收敛的 Static：唯一匹配时直接复用，没有匹配时以持久请求意图创建独立 Static run，多个匹配时停止并要求明确选择。新 Static workflow 完成提交、等待和 CHGCAR 归档后，在 `start_dos` 检查点再次核对项目/run 停止围栏，再通过同一公共入口创建独立 DOS run。DOS manifest 固定记录实际 `source_static_run`，Static manifest 记录 `downstream_dos_run`。中断恢复依靠 workflow 检查点和提交意图复用原 run；Static 未收敛、失败、停止或提交结果未知时不启动 DOS。

普通 DOS 使用 `reuse_or_create`；明确只重算 DOS 时用相同策略和固定 repeat_token；明确重算整条链时用 `force_new` 和固定 repeat_token。Static 复用还必须通过结构、输入哈希、ISPIN/LMAXMIX/LCHARG、CHGCAR 与远端收敛检查。

```json
{"action":"monitor","project_id":"实际项目","stage":"opt","run_id":"run-001","session_key":"原聊天完整sessionKey","interval_seconds":60}
```

已授权的新 OPT start 可附 session_key 自动绑定。其他阶段尚未提供同款监控渲染器，不宣称已覆盖。无活动任务时不启动新的监控。本机断网/关机后不能保证实时；未安装常驻系统服务，不保证重启后自动恢复。状态更新不等于额外通知消息。

## 验收

全套 unittest 276 项通过，包含 12 项新增安全测试：12 个并发/重复请求只分配一个 run；未知提交意图不重试；历史 workflow 复用；同条件明确重算保持独立；停止与在途提交互斥；停止后重试被拦；取消验证队列消失；部分失败不报全部成功；无关自动化保留；监控下一周期反映完成并退出；失败重试不创建计算；查询失败发布未知而非旧步数。所有新增测试使用临时目录、模拟远端和模拟 Gateway。Skill 格式校验通过。

真实 PBS 提交和用户页面验收未执行。已有 COHP process.lock ResourceWarning 保留，未将本次范围扩大为 COHP 引擎重写。

## 2026-10-27 全阶段卡片更新

card_monitor 已扩展至全部八阶段。start 附宿主真实 session_key 自动绑定；monitor 可补绑既有 run，包括已结束目标的一次终态刷新。Static→DOS 按 manifest 的 downstream_dos_run 跟随，COHP 按 pipeline/progress.json 跟随明确子 run。计算 completed 但 workflow 尚在提取/绘图时继续轮询；整个 workflow 完成且实时核实完成才退出。保留原 Markdown 布局与 plan 标签，附实际核实时间；查询不可靠显示 unknown。此程序不调用模型、不提交计算。

session_key 必须由调用宿主提供；不猜测会话。完全访问的模型仍可忽略文档，所以不能将 Skill 约束宣称为操作系统隔离。旧 agentTurn 巡检应另行停用，避免与此监控同时覆盖卡片。
