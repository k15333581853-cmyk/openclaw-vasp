---
name: server-connection-setup
description: 配置本项目服务器连接：SSH 菜单或 api_token 路径、填写或授权复制 server_config.json、只读验证登录/队列/远端软件/POTCAR。
metadata: {"openclaw":{"os":["linux"]}}
---

# 服务器连接配置与只读验证

ROOT 为 `/home/YOUR_USER/.openclaw/workspace/vasp`。连接配置在**用户目录、不在仓库内**：
`~/.config/vasp-research-agent/server_config.json`（`linux/server_sync.py` 的 `USER_CONFIG_FILE`）。
配置不随检出走——换机器、轮换凭据、首次搭建都要重跑本流程。

与 `runtime-support`（只读核查口径）、`research-env-check`（环境缺口定位）分工：那两份只判定"环境是否就绪"；
本 Skill 负责**写入连接配置并只读验证连通**。本 Skill 不提交计算——要真正跑一个阶段，转 `workflow-execution`。

字段语义、两条路径的字段对照与取法见[连接配置契约](references/connection-contract.md)，在第 2、3 步取字段时读取。

## 步骤

1. **固定范围**：只写 `~/.config/vasp-research-agent/server_config.json` 及其父目录权限。
   不提交/取消/恢复计算，不写远端，默认不读原项目的私有配置，不打印任何秘密值。
   完成判据：本轮写入只有该配置文件；零提交类调用。

2. **核对现状（只看存在性与字段名）**：
   - `server_config.json` 与同目录 `agent.json` **分别**报存在性；目录整体不存在时两个都缺。
   - 加载顺序：用户目录 → 回退 `linux/server_config.json`（旧检出兼容）。两者皆无时 `load_config()`
     以 `sys.exit` 结束并自带 mkdir/cp/chmod 提示——那个 SystemExit 是预期信号，不是崩溃。
   - 报告字段只写"有/无 + 字段名"，不写值。
   完成判据：给出存在性与字段名清单，无任何值。
   坑：原项目配置在另一个命名空间（`~/.config/school-server-tools/`），默认只当"有哪些字段"的参考，
   **不是取值来源**；只有操作者显式授权复制时才走第 4 步的授权分支。

3. **选路径并定字段**（依据 `server_sync.py` 的 `open()` 分支与 `jumpserver_api.py`）：
   - 菜单路径（`auth_method` 缺省）：`host` `port` `username` `key_filename`（或 `bastion_password`）
     `asset_id` `account_id` `target_password` `remote_dir`。
   - api_token 路径（`auth_method="api_token"`）：`host` `port` `api_key_id` `api_key_secret`
     `api_asset_id` `api_account` `target_password`（+ `api_url`，仅当 API 与 SSH 不同主机）。
   - 决策规则：能拿到 JumpServer API 凭据就选 api_token——菜单路径依赖堡垒机提示符原文
     （`Opt>` / `ID>` / `password:`），且 SSH 失败最多重试 8 次并递增退避；API 路径无菜单依赖。
   - api_token 路径**不读** `username`（登录名由 `JMS-<token id>` 拼出），也不读
     `asset_id`/`account_id`/`key_filename`。
   - 模板 `linux/server_config.example.json` **只覆盖菜单路径**；api_token 需手加 `auth_method` + 4 个 api_* 键。
   完成判据：路径已定、必需键清单已发布、已知哪些值只有操作者能给（菜单数字 ID、`remote_dir`、全部秘密）。
   `remote_dir` 只管**文件传输**落点，与计算项目的 `remote_base`/`remote_root` 不是一回事，别互相替代
   （见连接配置契约的路径语义段）。

4. **写入配置**：秘密值必须由操作者写——`load_config()` 是纯 `json.load`，`target_password` 与
   `api_key_secret` 按字面字符串读取，消费者**没有**环境变量或 SecretRef 间接层，秘密库接不上
   （除非改代码）。三选一：(a) 操作者写整个文件；(b) 写好非秘密骨架，操作者只补秘密键；
   (c) 操作者显式授权复制原项目那份现成配置。
   目录 0700、文件 0600；用文件工具写，不在命令行回显值。
   **(c) 授权复制分支**：仍不读值、不回显，只做整文件搬运——
   先查目标是否已存在，**存在就不覆盖**并停下报告；目录 `mkdir -p` 后 `chmod 700`；用
   `cp --no-preserve=mode` 复制后 `chmod 600`；只对比两侧 sha256 确认字节一致，不打印内容；确认源文件
   时间戳与权限未变。复制保留原配置的**现有认证方式**（`auth_method` 是 `api_token` 就仍是 `api_token`），
   不擅自改字段。
   完成判据：(a)/(b) 分支——文件存在、权限 0600/0700，并列出仍待操作者补的键名；
   (c) 分支——文件存在、权限 0600/0700、两侧 sha256 一致、源文件未变，且**按第 3 步定下的路径**
   核对该文件字段齐备（复制来的字段集必须满足所选路径的必需键；不满足就报告缺哪个键，不要自行补值）。

5. **只读验证（四项，禁止提交）**：
   - 登录：在 ROOT 下跑 `.venv/bin/python linux/server_sync.py status` → hostname/date/pwd/`ls remote_dir`/
     df/nvidia-smi/队列。纯读。
   - 队列：`vasp_query_queue` 工具，或工作流脚本 `{"action":"query","kind":"queue"}`（只接受这两个键）
     → 一次实时 `qstat -f -u $USER` 快照。读 `status`/`freshness`/`verified`：`completed`+`current`
     +`verified:true` 才算可靠；`unknown`+`queue_unavailable` 是**未知**，不等于"没有作业"。
   - 远端科研软件：在**远端**查（本机 PATH 没有是正常现象，不能据此下结论）。**以 PBS 模板实际调用的
     路径为准，不以 PATH 为准**——`linux/vasp/templates/common/runvasp.pbs` 的 `EXEC=` 行是权威
     （实测 `/public/apps/vasp.5.4.4/bin/vasp_std`）。该行不被任何阶段代码改写：`opt` 直接复制模板，
     `band`/`bader`/`cohp` 只用正则替换 `#PBS -N`（及 `-e`/`-o`）标志，`static` 继承 01_opt 的副本。
     判"能跑"要三样齐全：该路径有执行位、`ldd` 的 `not found` 数为 0、启动器 `mpirun` 存在——
     逐条查法见连接配置契约的"VASP 可执行文件：以 PBS 模板为准"。
     `vaspkit`/`bader`/`lobster` 用 `command -v` 即可。PBS 机器上 `squeue` 不存在是正常的，查 `qstat`/`qsub`。
   - POTCAR：登录后到远端核对 `linux/vasp/core/potcar/config.json` 的 `potcar_dir` 是否存在，
     并抽查所需元素的 `POTCAR` 子目录。
   - 远端缺执行位、缺依赖等需要改远端状态时**不改**：列出**准确绝对路径**与**最小修改命令**
     （如 `chmod u+x <单个路径>`），不用通配符（会误改同名文件），不动历史数据、不清理旧目录；
     等操作者确认后再执行。
   验证路径不触碰 `workflow_jobs.submit()`，全程无 `qsub`。
   完成判据：四项各有"已核实/未知 + 原因"；零提交调用；发现的权限问题只给方案、未执行。
   坑：传输层错误（timeout / bundle not connected）先**原样重试同一调用一次**再下结论
   （实测：队列查询 timeout 与 "not connected" 重试后均恢复）。

6. **远端脚本长度**：超过一条短命令的远端探测走 `remote.workflow_jobs.remote_call` /
   `remote.python_exec.run_python`（zlib+base64 载荷 + `python3 -c`），不要把长脚本拼进
   `JumpSession.run()`——堡垒机 PTY 对长命令串会截断/解析失败。每次 `remote_call` 另开并关闭一个会话
   （会重新认证）。
   完成判据：远端探测无长内联脚本。

7. **汇总**：报告所选路径、配置权限、四项验证结论（已核实/未知+原因）、仍缺项（如 `remote_dir` 未定、
   `agent.json` 仍缺），并明写"未提交任何计算"。
   `agent.json`（独立 Agent 的模型配置）是另一个文件，不属本任务；OpenClaw 的 MiniMax 配置归 OpenClaw。
   完成判据：含上述各项；无提交类动作。
