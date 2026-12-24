# 连接配置契约

ROOT `/home/YOUR_USER/.openclaw/workspace/vasp`。权威来源是代码，不是本文件；本文件记录"字段语义与取法"，
变动后按 `linux/server_sync.py`、`linux/jumpserver_api.py` 重新核对。

配置文件：`~/.config/vasp-research-agent/server_config.json`
（`linux/server_sync.py` 的 `USER_CONFIG_FILE`；回退 `linux/server_config.json` 属旧检出兼容）。
目录 0700、文件 0600。缺失时 `load_config()` 打印 mkdir/cp/chmod 提示后 `sys.exit`。

## 两条路径的字段对照

`server_sync.py` 的 `JumpSession.open()` 按 `auth_method` 分流：`api_token` 走 API，否则走 SSH 菜单。

| 字段 | 菜单路径 | api_token 路径 | 含义与取法 | 秘密 |
|---|---|---|---|---|
| `host` | 必需 | 必需 | JumpServer 堡垒机主机 | 否 |
| `port` | 默认 2222 | 默认 2222 | SSH 端口 | 否 |
| `username` | 必需 | **不读** | 堡垒机登录名。api_token 路径用 `JMS-<token id>` 拼出登录名 | 否 |
| `key_filename` | 必需（或 `bastion_password`） | **不读** | 本机私钥路径。菜单路径里文件不存在就退到 `bastion_password`，两者都无则 `sys.exit` | 否（路径敏感） |
| `bastion_password` | `key_filename` 的替代 | 不读 | 堡垒机密码 | 是 |
| `asset_id` | 必需 | **不读** | 堡垒机菜单里的资源数字 ID，只有操作者知道 | 否 |
| `account_id` | 必需 | **不读** | 堡垒机菜单里的账户数字 ID，只有操作者知道 | 否 |
| `api_key_id` | 不读 | 必需 | JumpServer API 密钥 ID | 是 |
| `api_key_secret` | 不读 | 必需 | API 签名用 HMAC 密钥，**不是**登录密码 | 是 |
| `api_asset_id` | 不读 | 必需 | API 侧资源 UUID | 否 |
| `api_account` | 不读 | 必需 | API 侧账户 UUID | 否 |
| `api_url` | 不读 | 可选 | API 基址，默认 `https://<host>`；API 与 SSH 不同主机时必须显式给 | 否 |
| `target_password` | 必需 | 必需 | 计算节点账户密码。菜单路径用它回答密码提示；api_token 路径把它作为 `input_secret` 传给 API | 是 |
| `remote_dir` | 必需 | 必需 | 远端工作目录。`status`/`list` 会 `ls` 它 | 否 |
| `auth_method` | 缺省即菜单路径 | 必须为 `api_token` | 路径开关 | 否 |

坑：模板 `linux/server_config.example.json` 只覆盖菜单路径，`api_key_id`/`api_key_secret`/
`api_asset_id`/`api_account`/`auth_method` 都要手加。`target_password` 在两条路径里语义不同但字段同名。

## 路径语义：remote_dir ≠ remote_base ≠ remote_root

三个远端路径来自不同层，**不可互相替代**：

| 路径 | 定义处 | 含义 | 谁用 |
|---|---|---|---|
| `remote_dir` | `server_config.json` | 连接配置的**文件传输**落点 | `server_sync.py` 的 `status` 会 `ls` 它、`list` 默认列它；上传下载的默认远端位置 |
| `remote_base` | `project.json`（`core/project.py` `DEFAULT_REMOTE_BASE` = `/public/home/YOUR_ACCOUNT/ExampleGroup`） | 计算项目的**基路径** | 建项目时写入 `project.json`；`ensure_project(remote_base=...)` 可覆盖 |
| `remote_root` | `project.json`（`core/project.py`：`f"{remote_base.rstrip('/')}/{project_id}"`） | **本项目**的计算根 = `remote_base/<project_id>` | 各阶段拼 run 目录的根 |

run 级路径再由 `remote_root` 派生：`core/run.py` 的 `remote_run_path(remote_root, stage, run_id)`
→ `<remote_root>/<阶段目录>/<run-NNN>`；差分与 COHP 另有 `core/project.py`
（`<remote_root>/04_chgdiff/<component>/<run_id>`）与 `core/cohp.py`
（`<remote_root>/08_cohp/<component>/<run_id>`）。

坑：`remote_dir` 是**传输**用的账号工作目录（如 `/public/home/YOUR_ACCOUNT`），里面是各人项目目录；
把计算项目的 `remote_base`/`remote_root` 设成 `remote_dir` 根下会与既有项目撞目录。
`remote_dir` 与 POTCAR 的 `potcar_dir` 虽常同属一个 `/public/home/...` 基路径，也要分别核对。

## 两条流程实际发生什么

**菜单路径**：SSH 连堡垒机 → 读到 `Opt>` 提示 → 发 `asset_id` → 读到 `ID>` → 发 `account_id` →
匹配到 `password:` → 发 `target_password`（为空则交互 `getpass`）→ 探测 shell 提示符。
菜单路径依赖提示符原文，堡垒机界面一改就断；SSH 失败最多重试 8 次，每次退避递增。

**api_token 路径**：`jumpserver_api.request()` 用 `api_key_id`/`api_key_secret` 做 HMAC-SHA256 签名，
POST `/api/v1/authentication/connection-token/`（body 带 `asset`/`account`/`protocol`/`connect_method`/
`input_secret`）→ 拿到 token → 用 `JMS-<id>` + token 作密码直连 SSH。
签名细节见 `linux/jumpserver_api.py`（`(request-target)`/`accept`/`date` 参与签名），不在此重复。

## 秘密值怎么落地

`load_config()` 是纯 `json.load`，`target_password` 与 `api_key_secret` 按字面字符串使用，
**没有**环境变量或 SecretRef 间接层。秘密库无法直接喂给这个消费者（除非改代码）。
所以：要么操作者自己写整个文件，要么模型写好非秘密骨架、操作者只补秘密键，
要么操作者显式授权直接复制一份现成配置（分支见下）。
任何情况下都不要把秘密值写进源码、文档、Skill 或命令行。

原项目配置在 `~/.config/school-server-tools/server_config.json`（另一个命名空间）。
默认只照它的**键名集合**核对字段齐备，**不读值、不复制**。
仅当操作者**显式授权**复制整份配置时，才走该分支：目标存在就停下不覆盖；目录 0700、文件 0600；
`cp --no-preserve=mode` 后 `chmod 600`；只比 sha256 确认字节一致，不打印内容；确认源文件权限与时间戳未变；
保留原配置的**现有认证方式**（`auth_method` 为 `api_token` 就仍是 `api_token`），不擅自改字段。

## 只读验证清单

| 验证 | 命令 | 可靠判据 |
|---|---|---|
| 登录 | ROOT 下 `.venv/bin/python linux/server_sync.py status` | 输出 hostname/date/pwd/ls/df/GPU/队列，无异常 |
| 队列 | `vasp_query_queue` 或 `{"action":"query","kind":"queue"}` | `status=completed` + `freshness=current` + `verified=true` |
| 远端软件 | 远端查 vaspkit/bader/lobster（`command -v`）+ VASP 按模板 `EXEC=` 查（见下节） | 逐个给出存在/缺失/无执行位 |
| POTCAR | 远端查 `potcar_dir` 及所需元素 `POTCAR` 子目录 | 目录存在 + 元素抽查 OK |

坑：`./linux/bin/s_status` **不存在**——`linux/bin/` 只装 `s_vasp_*` 系列（`deploy-local.py` 的 NAMES 列表），
`school-tools` 里的 `s_status)` 分派项在本项目无对应软链；全局 `~/.local/bin/s_status` 指向**原项目**
`school-server-tools`，用它会绕开本项目的隔离与配置路径。要看服务器状态就用上面的
`.venv/bin/python linux/server_sync.py status`。

坑：PBS 机器上无 `squeue` 属正常，查 `qstat`/`qsub`（在 `/opt/pbs/bin`）。

## VASP 可执行文件：以 PBS 模板为准

权威是**模板的 `EXEC=` 行**，不是 PATH、也不是 `command -v`。

```bash
grep -n 'EXEC=' linux/vasp/templates/common/runvasp.pbs
```

实测 `EXEC=/public/apps/vasp.5.4.4/bin/vasp_std`，该行**不被任何阶段代码改写**：`opt` 直接复制模板；
`band`/`bader`/`cohp` 只用正则替换 `#PBS -N`（及 `-e`/`-o`）标志；`static` 继承 01_opt 的副本。
所以查一次模板即覆盖全部阶段。

判"能跑"要**三样齐全**，缺一即报"不可跑"并附原因：

1. **执行位** — `ls -l <EXEC 路径>` 看 `-rwxr-xr-x`。
2. **动态库** — `ldd <EXEC 路径>` 的 `not found` 计数为 0。实测依赖 MKL 2018.5.274、Intel MPI 2018
   （`libmpifort.so.12`/`libmpi.so.12`）、`libstdc++.so.6` 等全部解析。
3. **启动器** — 模板用 `mpirun -np $NP $EXEC`，故 `command -v mpirun` 须存在
   （实测 Intel MPI 2018 Update 4）。

坑：PATH 里另有 `.../APP/vasp.5.4.4/build/{std,gam,ncl}/vasp`，实测为 `-rw-rw-r--`（无执行位）。
**它不是模板调用的那个文件**，缺失执行位不构成提交阻塞——只有模板 `EXEC=` 指向的文件才决定成败。
按 PATH 扫 `vasp` 项会得出"跑不了"的错误结论。`command -v vasp`/`vasp_std` 也恒为空：PATH 项是
**二进制文件本身**而非目录，`command -v` 只在目录里找同名可执行文件。

真要改远端权限时：列**准确绝对路径**+**最小修改命令**（如 `chmod u+x <单个路径>`），不用通配符，
不动历史数据，等操作者确认后再执行。

队列失败时 `status=unknown` + `error.code=queue_unavailable`，并带警告
"本次队列未可靠核实，不能据此回答没有运行任务"——**未知 ≠ 没有作业**。
远端软件必须在远端查；本机 PATH 里没有 VASP/VASPKIT/Bader/LOBSTER 是正常现象。

POTCAR 库路径在 `linux/vasp/core/potcar/config.json` 的 `potcar_dir`（远端绝对路径，本机不可判定），
登录后到远端确认（见上表路径语义）。

## 远端探测的执行方式

- 短命令：`JumpSession.run()` 即可。
- 长脚本：用 `remote.workflow_jobs.remote_call()`（内部 `remote.python_exec.run_python()`，
  zlib+base64 载荷 + `python3 -c` 载入）。直接往 `run()` 里塞长命令串会被堡垒机 PTY 截断。
- `remote_call()` 每次另开并关闭一个会话，等于重新认证一次。
- 验证路径一律不碰 `workflow_jobs.submit()`。
