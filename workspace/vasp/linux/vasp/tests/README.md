# 测试

在新项目根目录运行：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=linux:linux/vasp .venv/bin/python -m unittest discover -s linux/vasp/tests -q
PYTHONDONTWRITEBYTECODE=1 linux/mcp/matplotlib/.venv/bin/python linux/vasp/tests/mcp_query_check.py
PYTHONDONTWRITEBYTECODE=1 linux/mcp/matplotlib/.venv/bin/python linux/vasp/tests/mcp_stdio_check.py
```

真实分析/原生图形需要明确的来源，可只读引用旧数据，实际写入临时目录：

```bash
VASP_TEST_WORKSPACES_ROOT=/home/YOUR_USER/YOUR_ACCOUNT/school-server-tools/workspaces PYTHONDONTWRITEBYTECODE=1 linux/mcp/matplotlib/.venv/bin/python linux/vasp/tests/mcp_analysis_check.py
VASP_TEST_WORKSPACES_ROOT=/home/YOUR_USER/YOUR_ACCOUNT/school-server-tools/workspaces PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=linux:linux/vasp linux/mcp/matplotlib/.venv/bin/python linux/vasp/tests/agent_mcp_check.py
```

不加 --live 的 Agent 集成使用脚本模型，不请求在线模型。--live 会请求用户配置的在线服务，不能默认运行。
agent_extraction_check.py --execute 会联机创建隔离的提取临时目录，本次不运行；代码保留以便后续明确验收。
mcp_vesta_check.py 缺少真实源时应 SKIP/非零退出，可通过 ELF_SOURCE/CHGDIFF_SOURCE 明确提供来源。
旧项目历史迁移专用测试未复制。当前隐藏 run 布局断言仍保留。
