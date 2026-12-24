# 查询默认精简结果

2026-10-26：Query MCP 五个工具、s_vasp_query CLI、Skill JSON query/status 使用同一展示层 `core/query_response.py`。内部 `core/query.py` 返回格式保持不变，计算流程、身份校验和卡片监控继续读取完整原始数据。

- 默认 `detail=false`：保留项目/阶段/分支/run、状态来源、核实时间、freshness/verified、正常结束/收敛、警告和迭代进度。run 查询不返回完整文件清单，只返回数量；具体产物路径使用 results。
- `detail=true` 恢复完整诊断字段；没有删除日志、结果文件或修改科学判据。
- 列表默认 20 项，`limit` 取 1–100，`offset` 为非负整数。详情仍分页。`pagination.<集合>` 给 total、offset、limit、has_more、next_offset，客户端只在需要时继续读取。
- results/exports/available_actions 分别统计分页，同一请求使用同一个 offset/limit。各集合可能在不同页结束，以自己的 has_more 为准。数据变化期间不承诺快照游标一致性。
- 队列总数是全部作业数，不能将一页长度当全部任务；查询失败依旧 unknown、verified=false，计数不伪装成零。
- 警告代码保留，摘要里的超长警告文字限制 512 字符并注明 text_truncated；详情保留原文。摘要不是固定 token 上限，具体大小取决于目标、警告和来源数量。

CLI 示例：`s_vasp_query run <project> dos run-001 --detail --limit 20 --offset 0`。

Skill JSON 示例：

```json
{"action":"query","kind":"runs","project_id":"实际项目","stage":"dos","limit":20,"offset":0}
```

新参数见 Query MCP 实际工具 schema。已通过 OpenClaw mcp reload 清理运行时缓存，下次构建使用新服务；未改客户端注册、其他客户端或 Gateway 配置。

验收：282 项 unittest；真实 MCP stdio 在临时工作区验证默认摘要、详情、翻页、旧参数兼容与非法路径拒绝，前后文件快照一致。真实数据仅本地只读比较：DOS run-001 返回体由 4882 字节减为 2006 字节（58.9%），OPT 由 1628 减为 1417 字节（13.0%）；这些为 JSON 字节数，不是 token 计费统计。本次未提交、恢复或取消真实计算，未进行远端查询。
