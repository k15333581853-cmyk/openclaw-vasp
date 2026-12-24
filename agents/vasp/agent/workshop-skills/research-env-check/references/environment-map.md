# 环境地图

ROOT `/home/YOUR_USER/.openclaw/workspace/vasp`。每行给权威来源、实际路径、判读口径。核对时以"权威来源"为准；"实际路径"是本机当前状态，变动后按权威来源重新定位。

## 解释器与服务

| 项 | 权威来源 | 实际路径 | 判读 |
|---|---|---|---|
| 根解释器 | `linux/requirements.txt` + `linux/install.sh` | `ROOT/.venv/bin/python` | 跑业务代码与 `vasp_workflow.py`；不含 fastmcp/mcp/yaml/requests 属正常 |
| matplotlib 服务 | `linux/mcp/matplotlib/requirements.txt` | `linux/mcp/matplotlib/.venv/bin/python` | 含 fastmcp；query/analysis/matplotlib 三服务共用此解释器 |
| vesta 服务 | `linux/mcp/vesta/requirements.txt` | `linux/mcp/vesta/.venv/bin/python` | 用 `mcp.server.mcpserver`，不含 fastmcp/numpy/PIL 属正常 |
| 解析入口 | `linux/vasp/core/service_env.py` | — | `service_python(svc)` / `service_env(svc)`；覆盖仅 `matplotlib`、`vesta` |
| 旧环境 | `service_env.legacy_env` | matplotlib→`/home/YOUR_USER/.openclaw/workspace/.venv`（ROOT 上一级，不存在；**别与 ROOT 自己的 `<ROOT>/.venv` 混淆**）；vesta→`~/.local/opt/vesta-mcp/.venv`（存在） | 存在≠可用；仅当 `*_MCP_ENV` / `*_MCP_PYTHON` 显式覆盖时才是权威 |

## MCP 注册与发现

| 项 | 权威来源 | 实际路径 | 判读 |
|---|---|---|---|
| 服务注册 | `~/.openclaw/openclaw.json` → `mcp.servers` | 4 个：query / analysis / matplotlib / vesta | 顶层无 `mcpServers`；`command` 才是实际解释器 |
| 注册模板 | `linux/mcp/config/servers.example.toml` | — | 占位模板，合并前替换绝对路径 |
| 服务源码 | `linux/mcp/<svc>/server.py` | — | query/analysis 把 `ROOT/linux`、`ROOT/linux/vasp` 插入 `sys.path`；`linux/mcp/query/.venv`、`linux/mcp/analysis/.venv` 不存在属正常 |

注册存在 ≠ 服务发现成功 ≠ 真实连接成功 ≠ 真实计算。四者分别报告。

## 私有配置

| 项 | 权威来源 | 实际路径 | 判读 |
|---|---|---|---|
| 服务器连接 | `linux/server_sync.py` `USER_CONFIG_FILE` | `~/.config/vasp-research-agent/server_config.json` | 目录整体不存在时该文件与 `agent.json` 都缺 |
| 旧检出回退 | `server_sync.py` `LEGACY_CONFIG_FILE` | `linux/server_config.json` | 都不存在 → 连接能力不可用 |
| 模板 | `linux/server_config.example.json` | — | 只覆盖菜单路径；api_token 路径另需 `auth_method` + `api_key_id`/`api_key_secret`/`api_asset_id`/`api_account` |
| Agent 模型配置 | `linux/vasp/core/agent/config.py` `PRIVATE_CONFIG` | `~/.config/vasp-research-agent/agent.json` | 与 OpenClaw 的 MiniMax 配置分开管 |

字段齐备性判定只报字段名，不打印值。写入配置与只读验证连通属 `server-connection-setup`（含操作者授权复制分支）。
远端路径分三层：`remote_dir`（传输）≠ `remote_base`（项目基路径）≠ `remote_root`（项目计算根），详见连接配置契约。

## 远端部署依赖

本机不可判定，归"需远端确认"。远端探法与坑见 `server-connection-setup`（含"VASP 以 PBS 模板的 `EXEC=` 行为准"
与"远端权限问题只列准确路径+最小改法待确认"两条）。

| 项 | 权威来源 | 说明 |
|---|---|---|
| POTCAR 库 | `linux/vasp/core/potcar/config.json` → `potcar_dir` | 远端绝对路径，本机不存在属正常；登录后到远端核对目录与元素子目录 |
| VASP / vaspkit / bader / lobster | 远端服务器；VASP 的权威是 `linux/vasp/templates/common/runvasp.pbs` 的 `EXEC=` 行 | 本机 PATH 无此命令属正常。远端：vaspkit/bader/lobster 用 `command -v`；**VASP 按模板 `EXEC=` 查执行位+`ldd`+`mpirun`**，不以 PATH 为准 |
| PBS qsub/qstat | 远端服务器 | 同上；PBS 机器无 `squeue` 属正常，查 `qstat`/`qsub` |

## 原生绘图与辅助库

| 项 | 权威来源 | 实际路径 | 判读 |
|---|---|---|---|
| VESTA 可执行 | `vesta_capabilities` 工具 | `~/.local/opt/VESTA/VESTA-core` | 需 `-nogui` 令牌；`/opt/vesta` 不存在属正常 |
| VESTA 运行库 | `vesta.env` 的 `VESTA_LIB_DIR` | `~/.local/lib/vesta` | 由 `~/.local/bin/VESTA` 包装脚本 source |
| ELF 2D 辅助库 | `linux/mcp/vesta/native/vesta_2d.c` 的 sha256 前 16 位 | `~/.cache/vasp-research-agent/vesta-2d-<摘要>.so` | 摘要现算；缺失可用 gcc 现场重编 |
| 差分辅助库 | `linux/vasp/postprocess/backends/vesta/vesta_chgdiff_native.c` 的 sha256 前 16 位 | `~/.cache/vasp-research-agent/vesta/chgdiff-<摘要>.so` | 同上 |
| offscreen 库 | `linux/mcp/vesta/vesta_mcp/runner.py` 候选顺序 | 包目录 → `linux/mcp/vesta/offscreen/` → `~/.local/opt/vesta-mcp/offscreen/` | 前两处本机为空，实际生效第三处（外部旧安装） |

辅助库摘要现算方式：

```bash
cd /home/YOUR_USER/.openclaw/workspace/vasp
python3 -c "
import hashlib,pathlib
for rel in ('linux/mcp/vesta/native/vesta_2d.c','linux/vasp/postprocess/backends/vesta/vesta_chgdiff_native.c'):
    p=pathlib.Path(rel)
    print(rel, hashlib.sha256(p.read_bytes()).hexdigest()[:16])
"
```

## 技能可见性

| 项 | 权威来源 | 判读 |
|---|---|---|
| 单个技能状态 | `openclaw skills info <name>` | 看 Visible to model / Available as command |
| 汇总 | `openclaw skills check` | 汇总计数主要来自捆绑第三方技能；按 source 过滤后再判断本项目技能 |

## 任务状态目录

| 项 | 实际路径 | 判读 |
|---|---|---|
| Agent 任务状态 | `~/.local/state/vasp-research-agent/agent` | 由 `linux/vasp/core/agent/journal.py` 解析 |
| 原生编译缓存 | `~/.cache/vasp-research-agent` | 辅助库按源文件摘要命名 |
| 通用试画 | `~/.local/state/vasp-research-agent/matplotlib/output` | 来自 `MPL_MCP_OUTPUT_DIR` 默认值 |
