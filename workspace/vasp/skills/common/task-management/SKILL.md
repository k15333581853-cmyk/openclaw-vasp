---
name: task-management
description: 管理本机 VASP 工作流的新建启动、后台进度、原 run 恢复与取消保留数据；区分 OPT 末态续算、PBS 状态及后处理状态，不负责任意服务器命令。
metadata: {"openclaw":{"os":["linux"]}}
---

# 计算任务管理

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 调用入口

读取[调用协议](references/call-protocol.md)。已有业务通过随附 scripts/vasp_workflow.py 固定参数执行，复用原工作流，不操作交互菜单、不编造计算 MCP。需要当前宿主有该项目文件及执行权限；工具不可用时报告缺口。

## 飞书入口

飞书会话先读 `../feishu-vasp/SKILL.md`：新计算使用 feishu_propose → 本人确认编号 → feishu_confirm；不要直接 start 或省略 session_key。飞书进度与通知使用 feishu_watch，不使用网页卡片监控。

## 已有模型到计算

用户说“对某模型做 opt/结构优化”时，读取 OPT Skill，通过本入口 resolve_model 按材料名/模型编号解析，再以返回的 source_model（structure_id、poscar_sha256）plan/start；同名多个版本先让用户选一个。不要要求手工提供 CIF 路径，不创建额外模型，不默认最新，不直接 qsub。计算项目默认同材料名，00_models 禁止作为计算项目。后续阶段仍须明确收敛计算 run，不用初始模型替代收敛上游。飞书保留提交确认。

## 新建与启动

先读对应科研 Skill，明确来源和阶段选项。plan 仅查本地，不分配 run、不连接服务器，不承诺远端就绪。已授权的新计算通过 start 执行；代码以项目、阶段、上游和选项保存提交意图，加锁防并发。同一请求返回已有 run，不会再建一个；意图已保存但结果未知时阻止自动重试。用户明确要求相同条件重算时，使用固定 repeat_token，重试仍使用同一 token，不能每次生成新 token 绕过防重。它含准备和后台启动，准备本身可能联机写入。启动回执记录实际 run，不能说计算完成。脚本固定来源并提前验证 DOS/COHP/Bader 选择；Bader 的指定来源适配复用已有 actions。

不要把 start 当“提交已有 prepared run”。当前没有单独的只准备、提交已有 prepared run 或通用同步 action；此类请求需核对当前已有接口，不通过再次 start 代替。

## 进度与恢复

```json
{"action":"status","project_id":"Pd","stage":"dos","run_id":"run-001","refresh_remote":true}
```

明确区分 calculation、workflow、postprocess。后台启动后返回 run/状态；若本轮会话继续跟踪，用宿主实际提供的 process/任务工具做有界检查，不保持一个模型调用等待数小时。

恢复原有 workflow：

```json
{"action":"resume","project_id":"Pd","stage":"dos","run_id":"run-001"}
```

只有明确 workflow 记录才可恢复，跳过成功步骤，保留原来源、选项和 Job ID。已取消流程不恢复，已完成不新建计算。OPT 正常结束未收敛的续算必须读 OPT Skill 并新建 run，不通过 resume 改参数。

提交响应未知、intent 存在但无可靠回执时先核对服务器和工作目录；不能自动再次 qsub/start。准备失败后可能已经有新 run，先查现场，不能把失败视为无副作用。

## 取消与数据

“全部停止”使用 `{"action":"stop_all","project_id":"真实项目"}`，不要只删除巡检。多个项目先列出明确目标并逐项目调用。它先持久禁止新提交，再检查并禁用明确绑定该项目的计算自动化，停止工作进程、取消记录中的 PBS 作业并核实队列；保留输入输出。逐项报告失败，不能把部分成功说成全部停止。不要把 qdel 与删除数据捆绑要求用户再次授权。

停止标记跨进程重启保留。**模型可调用的 JSON 入口不提供 enable**。需要重新开放项目时，由用户在真实交互终端运行 `linux/bin/vasp-enable-project <项目名>` 并输入项目名确认；开放后仍须按新计算请求重新 plan/start。已取消 run 不能恢复。

计算请求只允许调用本 Skill 的 JSON 入口；不得为完成一次计算而修改 `linux/`、`skills/`、模板或测试，也不得用 Python、shell、旧 CLI、直接 qsub 或内部模块绕过入口。DOS 请求必须先读 `dos-density-of-states`，并以 `stage=dos` 进入受保护的 Static→DOS 组合流程；不得把 DOS 请求改写成独立 Static 请求。


```json
{"action":"cancel","project_id":"Pd","stage":"dos","run_id":"run-001"}
```

用户明确取消指定任务即授权这次取消，无需再按工具重复询问。只停止该流程及绑定 PBS 任务，保留输入输出，不调用带删除选项的旧清理入口。CHGDIFF 指定 combined；COHP 指定第一步 01_singlepoint，按 progress 中实际后续 run 取消。失败可能已部分取消，必须逐分支查询；不能盲目重试或宣布全部成功。

## 删除与清理

删除计算 run 只有一个入口，禁止手写 shell、Python、`rm -rf` 或直接 ssh 删远端目录：

```json
{"action":"delete","project_id":"Pd","stage":"opt","run_id":"run-001","dry_run":true}
```

删除单位只有一个 run-NNN 目录（`04_chgdiff`、`08_cohp` 需另给 component）。阶段目录、项目目录、`00_models/`、`.run/` 管理记录一律不删；模型归建模那条线，本入口不碰。

默认动作是**归档**而不是删除：本地与远端同步移动到项目 `99_archive/<阶段>-run-NNN-<时间戳>/`，数据仍是同一份，可以移回原位。归档区永不自动清。

不可逆清除分两步：先 `mode=purge` 带 `archive_id` 和 `dry_run=true` 拿清单与 token，把清单给用户看过，再用同一 `archive_id` 带 `confirm=token` 执行。token 与当前内容绑定，内容变了就拒绝。

动手前入口固定核实五项：远端 PBS 队列里是否还有该目录的任务、该目录下是否有裸进程（qstat 只管 PBS 作业）、目录是否仍在被写入、是否被其他 run 作为上游依赖、是否已有有效结果。任一项不通过返回 `status=blocked` 且**一个字节都没删**，必须原样报告并停下，不得自行绕过围栏（例如自己再查一次队列然后手动删）。已有有效结果需用户确认后带 `force_results=true`；本地后台流程还在跑时带 `stop_first=true` 让入口先停后删。

`archived` 表示已归档（可逆），`purged` 表示已清除，`partial` 表示远端已处理而本地未处理，需要人工核对。回执里 `checks` 是五项核实的证据，`inventory` 是文件数与字节数，`record` 指向项目 `.run/logs/deletions.jsonl`。报告时写明归档位置或清除结果、队列核实时间、是否带 force_results。

## 长任务与通知

卡片必须区分“准备/提交完成”和“科学计算/归档完成”。不要用已完成的提交清单显示整个计算 100%。显示状态的实际核实时间和刷新周期；卡片更新时间不等于远端核实时间，旧快照不写“当前”。电子迭代 RMM/DAV 不是离子步，不能混称或根据单个能量值断言单调下降。

网页会话所有阶段统一使用无模型只读监控（飞书使用前述专用入口）：start 必须附当前宿主提供的真实 `session_key`，脚本自动绑定并启动每 60 秒更新。不要猜测聊天身份；宿主未提供时先获取，不能宣称已经绑定。已有任务可调用 `{"action":"monitor","project_id":"真实项目","stage":"dos","run_id":"run-001","session_key":"原聊天完整sessionKey","interval_seconds":60}`；CHGDIFF 指定 component=combined，COHP 指定 component=01_singlepoint。重复启动不会重复监控。

监控适用于 OPT、Static、DOS、Band、Bader、CHGDIFF、ELF、COHP。Static→DOS 自动跟随记录的下游 DOS run；COHP 跟随 progress.json 中的第二次单点和 LOBSTER。计算结束后继续跟踪提取、归档和绘图，整个 workflow 完成才标记完成。已完成任务也允许绑定以刷新最终卡片一次。查询失败显示未知和核实时间；完成、失败或取消后退出。保留原卡片标题、步骤标签、备注与布局，只更新状态。不要随后用模型工具覆盖同一张卡片，不要额外创建 agentTurn 巡检；运行状态交给无模型监控。

不要建立包含 start/resume/qsub 的周期巡检；周期监控只有读状态和更新卡片的权限。阶段衔接仅在已有授权下执行一次受保护的 start，不能把静态完成条件反复当作新的计算请求。卡片已经切换其他项目/run 时监控停止，不能覆盖新任务卡片。监控不等于额外通知；不要擅自创建外部通知渠道或重新启用已停任务。

本机断网/关机后远端可能仍运行；恢复本地流程前核对现场。不得承诺 Skill 本身保证常驻运行或消息送达。

