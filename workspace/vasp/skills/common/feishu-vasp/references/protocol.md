# 飞书调用方式

全部 JSON 通过 task-management/scripts/vasp_workflow.py stdin；session_key 必须来自实际宿主消息，不照抄示例。结果 status 失败或 unknown 时报告原因；不要自动重发写操作。

计划：
```json
{"action":"feishu_propose","session_key":"<真实飞书会话>","request":{"action":"start","project_id":"明确项目","stage":"dos","source":{"stage":"opt","run_id":"run-001"},"options":{}}}
```

确认（仅在本人明确回复后）：
```json
{"action":"feishu_confirm","session_key":"<同一真实飞书会话>","confirmation_id":"<工具返回的16位编号>"}
```

跟踪已有任务（不启动、不恢复计算）：
```json
{"action":"feishu_watch","session_key":"<真实飞书会话>","project_id":"明确项目","stage":"dos","run_id":"run-001","interval_seconds":120}
```

发送指定结果：
```json
{"action":"feishu_send_result","session_key":"<真实飞书会话>","project_id":"明确项目","stage":"dos","run_id":"run-001","path":"<该run/output下实际存在的绝对路径>"}
```

CHGDIFF 指定 component=combined，COHP 监控指定 component=01_singlepoint；跟随已记录的子 run。监控状态与日志在该 run 的 .run/logs/feishu-monitor/，确认状态在 ~/.local/state/vasp-research-agent/feishu/confirmations/；不删除未知状态以绕过防重。

飞书私有开关与接收人位于 ~/.config/vasp-research-agent/feishu.json；密钥仍由原 OpenClaw 私有配置持有，不复制入此文件。关闭 enabled 会阻止新的发送；已有监控将记录错误，停止单个监控应核对其 pid/process_token，不能取消其他任务。

检查宿主已收到的结构附件（仅解析，不导入）：
```json
{"action":"feishu_check_attachment","session_key":"<真实飞书会话>","path":"<宿主实际附件绝对路径>"}
```
明确要求入库时附 import_source=true、project_id=现有项目；复制到该项目 00_source/ 的唯一名称并记录哈希来源，不覆盖、不提交。只接受宿主媒体目录或附件目录中的 CIF/POSCAR/VASP，10 MiB 内。

比较 2–10 个明确 run 的本地历史：
```json
{"action":"feishu_compare","session_key":"<真实飞书会话>","targets":[{"project_id":"明确项目","stage":"opt","run_id":"run-001"},{"project_id":"明确项目","stage":"opt","run_id":"run-002"}]}
```
能量取原本地 OUTCAR 的 ASE 读取结果，缺失写 null；不同组成不直接按总能量排名，不自动连接远端或重算。

同步一个明确 run 到已配置台账（不查询远端、不提交计算）：
```json
{"action":"feishu_sync_ledger","session_key":"<真实飞书会话>","project_id":"明确项目","stage":"dos","run_id":"run-001"}
```
任务标识由项目/阶段/分支/run 固定生成；先查同标识再更新，避免重复行。每次 feishu_watch 更新同一目标台账行；同步错误记在监控 state 的 ledger_error，不干扰计算或消息通知。
