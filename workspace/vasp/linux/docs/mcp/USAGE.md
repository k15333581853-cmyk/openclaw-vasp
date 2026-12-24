# MCP 服务

| 服务 | 入口 | 环境 | 当前用途 |
|---|---|---|---|
| query | linux/mcp/query/server.py | Matplotlib .venv | 5 项只读查询 |
| analysis | linux/mcp/analysis/server.py | Matplotlib .venv | 11 项能力/检查/分析/提取/绘图工具 |
| matplotlib | linux/mcp/matplotlib/server.py | 自己的 .venv | 通用与 DOS/Band/COHP 专业渲染 |
| vesta | linux/mcp/vesta/server.py | 自己的 .venv | 原生结构、等值面及 ELF 二维导出 |

query：vasp_query_projects、vasp_query_runs、vasp_query_run、vasp_query_results、vasp_query_queue。
analysis：vasp_analysis_capabilities、vasp_check_structure、vasp_check_results、vasp_analyze_bader、vasp_extract_dos、vasp_extract_band，以及 vasp_analysis_plot_dos/band/cohp/elf/chgdiff。

工具参数、写入范围和具体行为通过真实 list_tools schema 与能力工具获得。project_id、stage、component、run_id、export_id 必须明确匹配；run 编号写 run-NNN。
114 是一组所选原子的加和；115 支持多组原子及轨道。DOS 提取自动出图，Band 提取后再用返回批次重绘。
提取实时核实远端完成，不提交 PBS；分析/重绘基于已有数据，不重跑 VASP/LOBSTER/Bader 可执行程序。
查询默认历史状态；文件清单不等于科学质量验收。

统一业务回执包含 status、target/source、data、files、logs、warnings/error 等；失败或部分失败不当作完成。
分析工具的写入限定所属 run/output 及 .run/logs，保留顺序批次和旧图，拒绝身份/路径越界或已知活动任务。
低层 VESTA 服务仍保留通用能力，不建议把任意通用文件/命令能力直接作为科研 Agent 工具开放；既有 Agent 使用受限 analysis 工具。

注册模板：[servers.example.toml](../../mcp/config/servers.example.toml)。复制后替换占位路径并按客户端格式合并，本次没有自动注册或重启任何现有服务。
query/analysis 的 WORKSPACES_ROOT 环境变量只允许由服务启动配置提供可信工作区；默认就是本项目 workspaces。测试使用临时工作区，不能据此自动绑定旧工作区。

建模目录更新（2026-11-02）：新生成模型统一归项目根 models/<材料名>/run-NNN/{input,output,.run}，与 workspaces 并列。参考结构库保留原分组；具体路径、接口和迁移说明见 linux/docs/mcp/MODELING.md。历史说明中“新模型归通用结构库”的描述由此替代。

用户最新确认（2026-11-02，覆盖此前项目根 models 方案）：建模数据统一放 workspaces/00_models/<材料名>/run-NNN/{input,output,.run}，00_ 前缀便于在工作区目录列表中置顶；计算项目与 00_models 同级。00_models 不作为计算项目，不创建 project.json。工具/测试/通用说明仍在 linux，参考 CIF 分组和私有配置位置不变。
