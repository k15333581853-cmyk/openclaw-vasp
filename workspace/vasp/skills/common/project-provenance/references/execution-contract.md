# OpenClaw / MiniMax 执行约定

这套 Skill 依赖本机项目 `/home/YOUR_USER/.openclaw/workspace/vasp`，按当前项目既有代码执行。MiniMax 负责理解、选择工作流、调用工具和解释回执；计算由本地代码、学校服务器、VASP/Bader/LOBSTER 等完成。不要在此流程里再请求独立终端 Agent 的模型 API。

## 选择和执行

1. 用户请求匹配对应科研 Skill；跨阶段问题按需读 common 下对应 Skill，不一次加载所有说明。
2. 首先核对真实项目、run、上游及导出批次。用户已明确且唯一匹配时继续，多候选只澄清缺失条件，不自动使用最新。
3. 查询/分析优先使用当前 OpenClaw 实际已发现的项目 MCP。工具不存在时不能编造调用；有本机执行权限则使用下面配套脚本，它调用相同查询、分析和公共工作流。
4. 新计算、恢复与取消目前走配套脚本，项目没有计算管理 MCP。不得用模拟接口或键盘盲输交互菜单代替。
5. 用实际工具完成用户已授权的操作，不把可执行请求只回复成“你可以运行……”。没有必要执行能力时报告缺什么，不声称已执行。

## 配套脚本

解释器：`/home/YOUR_USER/.openclaw/workspace/vasp/.venv/bin/python`

脚本：`/home/YOUR_USER/.openclaw/workspace/vasp/skills/common/task-management/scripts/vasp_workflow.py`

读取 [JSON 调用协议](../../task-management/references/call-protocol.md)。使用宿主实际提供的 exec/进程工具，在能访问本机 ROOT 的执行环境中调用。不要假定默认 sandbox 与宿主文件系统相同，不改变宿主权限配置来绕过失败。

安全传参的完整调用形态（示例仅查询能力）：

```bash
/home/YOUR_USER/.openclaw/workspace/vasp/.venv/bin/python /home/YOUR_USER/.openclaw/workspace/vasp/skills/common/task-management/scripts/vasp_workflow.py <<'VASP_REQUEST'
{"action":"capabilities"}
VASP_REQUEST
```

JSON 文本放在单引号限定的 heredoc，结束标识不得出现在请求数据中；不用 shell 字符串拼接、echo、eval 或未转义的用户路径。宿主支持 argv/stdin 的结构化进程接口时优先使用。每次传一个 JSON 对象，不附带自然语言。调用不需要模型 Key。

## 授权范围和写入

- 用户明确要求某次新计算可授权该阶段已说明的准备、提交和后处理，不逐工具重复询问。查进度不授权启动；重绘不授权重新计算；本轮编写 Skill 不授权真实计算。
- 新计算必须指定完整来源，同项目 source 使用 stage/component/run_id。源结构必须来自用户明确选择，不能根据例子造目标。
- 新计算新 run；参数变更或重算不覆盖旧 run。分析/重绘追加派生批次，保留历史结果。原项目 school-server-tools 和前身项目不写入、不绑定。
- input/output 放科学输入和结果；管理文件 `.run/run.json`、`.run/logs`；通用说明/代码不进入 workspaces。模板不接收运行结果回写。
- 私有连接与模型凭据不进源码或 Skill，不输出环境全量/配置全文。OpenClaw MiniMax 配置和独立终端 Agent 配置分别管理。
- 删除计算 run 只走 task-management 的 `delete` 动作：只删一个 run-NNN 目录，默认归档（可逆），不可逆清除需清单加 token 确认；不得手写 shell、Python、`rm -rf` 或直接 ssh 删远端，也不得自行绕过入口的队列、进程、依赖和结果核实。

## 结果、失败和长任务

- 读取业务 status、warnings/error、实际 target/source、workflow、Job ID 和产物。命令退出码 0 不能单独证明科学操作成功。
- planned 为本地检查；started/resumed 为流程启动/恢复回执，不表示计算完成。query 响应还需看 calculation/workflow/postprocess，而非只看工具是否完成。
- 缓存状态明确标 historical，实时查询失败为 unknown。队列消失不等于正常收敛；正常结束、数值收敛和科学质量分别报告。
- 写操作失败可能已创建 run、部分批次或提交意图。先查询现场、Job ID、回执及日志，不自动重发 start、不盲目 qsub、不自动删除失败目录。
- 用户请求新 DOS 计算时，默认授权必要的 Static→DOS 组合链：明确并核实 OPT 来源，新建 Static，只有在正常结束、电子收敛且 CHGCAR 已归档后才启动一次 DOS。阶段边界必须再次检查停止围栏；恢复时复用原 run 和提交回执。
- 进程工具返回 session ID 时跟踪原 session，不能再次执行写命令。长期 VASP 等待由既有后台工作流处理；OPT 卡片持续跟踪使用 task-management 的无模型 monitor，默认 60 秒；禁止把 start/resume/qsub 放入周期巡检。其他通知另按用户授权与宿主能力落实。
- 报告实际目标、动作、当前阶段、产物链接和尚未解决事项。只在本次产物存在且非空、归属正确时交付；配置目标比例不等于图像实测。

## 科学处理边界

沿用现有模板、计算参数、提取算法及绘图后端，不让模型为一次请求改科学实现。缺数据说明缺失，不自动补跑上游。ELF 使用 VESTA 原生二维切片，高度比目标 0.93、接受 0.91–0.95；差分使用原生黄/青，不伪造固定阈值。各阶段特有规则以对应 Skill 和当前实现为准。

用户说全部停止时使用 task-management 的 stop_all，不能只删定时任务。项目停止标记持久保留；只有用户明确重新开始才 enable。写操作一律使用受保护公共入口，不通过 server_sync exec 裸 qsub、旧菜单或任意 shell 绕过防重和停止围栏。
