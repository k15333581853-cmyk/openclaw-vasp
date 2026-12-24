---
name: query
description: 只读查询本机 VASP 项目、run、上游来源、结果批次或当前连接账号 PBS 队列，并区分本地历史状态与实时远端状态。
metadata: {"openclaw":{"os":["linux"]}}
---

# 查询项目、任务和结果

项目根 ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。首次操作先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`，以及[执行约定](../project-provenance/references/execution-contract.md)。用中文报告，通过当前 OpenClaw 工具执行，不要求用户手工进入菜单。

## 工具优先级

先使用实际已发现的 Query MCP，不凭名称假定已注册；工具命名空间前缀以宿主实际列表为准：

| 工具 | 参数与范围 |
|---|---|
| vasp_query_projects | 本地项目；可选 detail、limit、offset |
| vasp_query_runs | project_id；可选 stage、component |
| vasp_query_run | project_id、stage、run_id；分支阶段必须 component；refresh_remote 默认 false |
| vasp_query_results | 明确 project_id、stage、run_id、必要 component |
| vasp_query_queue | 连接账号的实时 PBS 队列；可选 detail、limit、offset |

没有该 MCP 但有本地 exec 时，读[调用协议](../task-management/references/call-protocol.md)，使用同一查询实现：

```json
{"action":"query","kind":"projects"}
```

```json
{"action":"query","kind":"runs","project_id":"Pd","stage":"dos"}
```

```json
{"action":"status","project_id":"Pd","stage":"chgdiff","component":"combined","run_id":"run-001","refresh_remote":false}
```

```json
{"action":"query","kind":"results","project_id":"Pd","stage":"dos","run_id":"run-001"}
```

```json
{"action":"query","kind":"queue"}
```

也可使用 ROOT/linux/bin/s_vasp_query 的已有 CLI；参数以 --help 为准，不让用户手工执行来替代可用工具。

## 精简结果与翻页

MCP、查询 CLI 和配套脚本 query/status 默认 summary：保留明确身份、状态来源/核实时间、收敛判断和警告，不返回整段远端诊断文本。状态查询只给产物数量，具体路径使用 results。列表默认 20 项，limit 范围 1–100，offset 为非负整数；pagination 按集合返回 total、has_more、next_offset。空页不等于没有项目/任务，先看 total 和 offset；队列 running_count/queued_count/active_count 是全账号总数，不是当前页数量。

需要完整字段才传 detail=true；详情里的列表仍分页，不自动一次拉取所有页。results 的 results、exports、available_actions 各有自己的分页记录，同次请求共用 limit/offset；按需要的集合取 next_offset。默认保留警告代码，长警告文字可能截断并带 text_truncated，此时详情可查完整文字。查询 CLI 对应 --detail、--limit、--offset。

```json
{"action":"query","kind":"runs","project_id":"Pd","stage":"dos","limit":20,"offset":20}
```

```json
{"action":"status","project_id":"Pd","stage":"dos","run_id":"run-001","detail":true}
```

## 解释口径

默认 local_record/cached_remote 是历史，queried_at 不是核实时间。用户问“现在算完了吗”时，在授权读取服务器的范围内 refresh_remote=true；失败为 unknown，不能回退历史成功冒充实时结果。

队列按连接账号跨项目显示，不需要先猜 run；“没有 PBS 作业”不等于服务器没有任何进程。队列失败不能回答空队列。PBS 退出不等于正常结束或收敛。

Bader/ELF 刷新为 not_applicable；LOBSTER 的 converged=null 不代表投影质量不合格或通过。available_actions 只是候选，文件存在不代表科学验收。查询不顺手修复记录、下载、提取、提交或取消。

