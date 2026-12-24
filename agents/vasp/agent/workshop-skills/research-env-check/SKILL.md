---
name: research-env-check
description: 科研环境核查：判定解释器、服务依赖、MCP 服务与断连恢复、私有配置、远端依赖、原生绘图库真缺；只读定位路径。
metadata: {"openclaw":{"os":["linux"]}}
---

# 科研环境核查

ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。先读 ROOT 下 `AGENTS.md`、`VASP目录存放规则.txt`、
`skills/common/project-provenance/references/execution-contract.md`，再开始核查。

与 `runtime-support` 的分工：那份定义报告口径、授权边界与脱敏要求；本 Skill 只负责**逐项定位真实路径、判定"真缺还是误判"**。两者都只读，都不提交计算——要真正跑一个阶段，转 `workflow-execution`。

逐项路径、权威来源与判读口径见[环境地图](references/environment-map.md)，在第 2、3、8 步核对具体路径时读取。

## 步骤

1. **固定范围**：只做读取与探测；不提交、取消、恢复计算，不改配置，不写工作区。先把被请求的核查项分成"本地可判定 / 远端可判定 / 需连接后判定"三类。
   完成判据：三类清单各非空或明确为空；本轮零提交类调用。

2. **解析解释器**：唯一权威是 `linux/vasp/core/service_env.py` 的 `service_env()` / `service_python()`，不要手写路径。
   ```bash
   cd /home/YOUR_USER/.openclaw/workspace/vasp && .venv/bin/python -c "
   import sys; sys.path.insert(0,'linux')
   from vasp.core import service_env
   print(service_env.project_root())
   print(service_env.service_python('matplotlib'))
   print(service_env.service_python('vesta'))
   print(service_env.legacy_env('matplotlib'), service_env.legacy_env('vesta'))
   "
   ```
   只有 matplotlib 与 vesta 两个服务。
   完成判据：两个 `service_python` 路径打印成功且文件存在；`legacy_env` 仅作对照打印。
   坑：`legacy_env('matplotlib')` 指向 `/home/YOUR_USER/.openclaw/workspace/.venv`（ROOT 的**上一级**，本机不存在；
   别与 ROOT 自己的 `<ROOT>/.venv` 混淆——那个存在且是主解释器），`legacy_env('vesta')` 指向
   `~/.local/opt/vesta-mcp/.venv`（存在但属旧环境）。旧环境存在**不是**可用的理由，也不构成缺口；
   有效覆盖只认 `MATPLOTLIB_MCP_ENV` / `VESTA_MCP_ENV` / `MATPLOTLIB_MCP_PYTHON` / `VESTA_MCP_PYTHON`。

3. **判定服务依赖真伪**：每个服务按**自己的** `linux/mcp/<svc>/requirements.txt`（钉版快照）核对，且用**该服务自己的解释器**导入；只把"清单里列出但导入失败"记为缺失。
   ```bash
   cd /home/YOUR_USER/.openclaw/workspace/vasp
   for s in matplotlib vesta; do
     echo "== $s"
     "linux/mcp/$s/.venv/bin/python" -c "
   import importlib.metadata as md
   req=[l.strip() for l in open('linux/mcp/$s/requirements.txt') if l.strip() and not l.startswith('#')]
   inst={d.metadata['Name'] for d in md.distributions() if d.metadata['Name']}
   miss=[r for r in req if r.split('==')[0] not in inst]
   print('MISSING:', miss if miss else '(none)')
   "
   done
   ```
   按**分发名**（distribution）核对，不按 import 名。用 `importlib.metadata` 而非 `import <名字>`：两者常不一致（`pillow`→`PIL`、`PyYAML`→`yaml`、`annotated-types`→`annotated_types`、`mcp-types`→`mcp_types`），用 import 名会产生大量假缺失。
   完成判据：每个服务给出"requirements 内缺失"集合，无则写空。
   坑（两条都会产出**假缺口**）：matplotlib 服务用 fastmcp SDK，vesta 服务用 `mcp.server.mcpserver`，后者不含 numpy/PIL/fastmcp 属正常；根 `.venv` 不装 fastmcp/mcp/yaml/requests 也属正常——它跑业务代码与工作流脚本，不跑 MCP 服务，权威是 `linux/requirements.txt`。**跨服务比较包集合得出的差异，一律不是缺口。**

4. **枚举 MCP 服务与实际解释器**：权威是 `~/.openclaw/openclaw.json` 的 `mcp.servers`（**不是**顶层 `mcpServers`）。
   ```bash
   python3 -c "
   import json,os
   d=json.load(open(os.path.expanduser('~/.openclaw/openclaw.json')))
   for k,v in d.get('mcp',{}).get('servers',{}).items():
       print(k,'|',v.get('command'),'|',v.get('args'))
   "
   ```
   完成判据：每个已注册服务的 name+command 已列出且 command 文件存在；未得出"缺服务解释器"的结论。
   坑：只有 vesta 用自己的解释器，其余服务共用 matplotlib 服务的解释器；`linux/mcp/query/`、`linux/mcp/analysis/` 没有独立 venv 目录。不要因这些目录无 `.venv` 而报缺口。注册与实际服务发现是两件事，都要查。

5. **MCP 能力发现与断连恢复**：对每个已注册服务调用其 capabilities/列出类工具，得到"服务已发现"。传输层错误（timeout、bundle `not connected`）先**原样重试同一调用一次**；重试成功即视为服务可用。
   完成判据：每个服务三选一结论——已发现 / 重试后可用 / 仍不可用；没有"假不可用"结论。
   坑：远端队列类查询在无凭据时失败是预期，结果是 unknown，**不是**"没有作业"；该失败也不否定本地服务。服务发现成功 ≠ 真实连接成功 ≠ 真实计算，三者分别报告。

6. **私有配置：存在性与字段**：文件 `~/.config/vasp-research-agent/server_config.json`，只报存在性与必需字段是否齐备，**不打印任何值**。
   必需字段按两条路径分列（菜单路径：`host`、`port`(默认 2222)、`username`、`key_filename` 或 `bastion_password`、`asset_id`、`account_id`、`target_password`、`remote_dir`；api_token 路径：`auth_method=api_token`、`api_key_id`、`api_key_secret`、`api_asset_id`、`api_account`、`target_password`）——完整对照与取法见 `server-connection-setup` 的连接配置契约。
   完成判据：输出只含布尔与字段名。
   坑：目录整体不存在时，`server_config.json` 与 `agent.json` **两个都缺**，分别报告；加载顺序是先用户目录、回退 `linux/server_config.json`（旧检出兼容），两者皆无即连接能力不可用。本步骤只读，不读原项目私有配置的值、不复制。
   本步只判"有没有、齐不齐"；要**写入**配置（含操作者授权复制分支）并只读验证连通，转 `server-connection-setup`，不要在本步改配置。

7. **远端部署依赖**：VASP、vaspkit、bader、lobster、qsub/qstat 属远端部署，本机 PATH 查不到是正常的；POTCAR 库路径在 `linux/vasp/core/potcar/config.json`（远端绝对路径），本机不可判定。
   完成判据：远端项归入"需远端确认"，本机侧不产生缺口结论。
   远端探法与坑见 `server-connection-setup`（含"VASP 以 PBS 模板的 `EXEC=` 行为准，不以 PATH 为准"
   "远端权限问题只列准确路径+最小改法待确认"两条）——本步骤只管把项归类，不在本机猜远端结论。

8. **原生绘图与辅助库**：
   - VESTA 可执行与运行库：问 `vesta_capabilities` 工具要 executable 与运行库目录（它还给出所需令牌如 `-nogui`）；`~/.local/bin/VESTA` 是包装脚本，从它 source 的 `vesta.env` 取 `VESTA_HOME` / `VESTA_LIB_DIR`。**不要假定 `/opt/vesta`。**
   - ELF 2D 辅助库：`~/.cache/vasp-research-agent/vesta-2d-<摘要>.so`，摘要是 `linux/mcp/vesta/native/vesta_2d.c` 的 sha256 前 16 位。
   - 差分辅助库：`~/.cache/vasp-research-agent/vesta/chgdiff-<摘要>.so`，摘要是 `linux/vasp/postprocess/backends/vesta/vesta_chgdiff_native.c` 的 sha256 前 16 位。
   - offscreen 库解析顺序（`linux/mcp/vesta/vesta_mcp/runner.py`）：包目录 → `linux/mcp/vesta/offscreen/` → `VESTA_HOME` 同级 `vesta-mcp/offscreen/`。前两处本机为空，实际生效的是第三处（外部旧安装）。
   - 摘要按源文件现算，缓存文件缺失可用本机 gcc 现场重编（不需联网）。
   完成判据：每个待用辅助库给出"存在（路径）/ 缺失但可本地重编"；VESTA 不可用时按既有规则停止原生绘图，不换绘图方法冒充。

9. **技能可见性**：`openclaw skills info <name>` 看 Visible to model / Available as command；`openclaw skills check` 看汇总。
   完成判据：本次会用到的技能逐个有 ready/visible 结论。
   坑：汇总里的"未就绪 / 缺需求"计数主要来自捆绑第三方技能，不等于本项目技能坏了；按 source 过滤后再判断。

10. **汇总口径**：四栏——已具备 / 真实缺口（缺什么、影响哪一步）/ 需远端确认 / 不可判定（unknown）。每条附证据来源。真实缺口只写"权威清单要求但实际没有"的项。
    结论可落到当日 `memory/YYYY-MM-DD.md`，按"已验证事实 / 待核实问题"分两节写，**不记任何凭据值**（只记路径、版本、判定与来源）；未核实项写进待核实节，不要写进已验证节。
    完成判据：报告含四栏；无提交类动作；无来自跨服务比较或远端本地猜测的"缺包/缺路径"结论。
