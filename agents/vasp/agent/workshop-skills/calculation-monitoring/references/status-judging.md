# 状态判读

ROOT `/home/YOUR_USER/.openclaw/workspace/vasp`。本文件记录"怎么读状态、怎么读对计数器、怎么选工具"。
权威来源是代码，不是本文件；变动后按 `linux/vasp/core/query.py`、
`linux/vasp/remote/query_status.py`、`linux/vasp/core/incar.py` 重新核对。

## 实时状态用项目自己的实现

`core/query.py:get_run(..., refresh_remote=True)` → `remote/query_status.py:observe()`，
返回 `remote_snapshot` 与 `calculation`。MCP 入口 `vasp_project_query__vasp_query_run`
（参数 `project_id`/`stage`/`run_id`/`component`/`refresh_remote`）。要看的字段：

| 字段 | 含义 |
|---|---|
| `calculation.source` | `"remote"` = 实时；`"local_record"` = 本地记录 |
| `calculation.freshness` | `"current"` / `"historical"` / `"unavailable"` |
| `calculation.verified` | 实时核实过才为 true |
| `calculation.status` | `running`/`completed`/`unconverged`/`failed`/`unknown` |
| `calculation.queue_state` | `R`/`Q` 等；作业离队后为空 |
| `calculation.normal_end` | OUTCAR 尾部有 `General timing and accounting` |
| `calculation.converged` | 优化阶段看 `reached required accuracy`；其他阶段看 `aborting loop because EDIFF is reached`（band 以 `normal_end` 为准） |
| `remote_snapshot.fatal` | vasp.out/batch.err 命中 VERY BAD NEWS / ZBRENT fatal / BRMIX very serious / segfault / MPI_ABORT / Error EDDDAV |
| `remote_snapshot.files` | 远端产物清单（`CHGCAR`/`CONTCAR`/`ELFCAR`… 的 true/false） |
| `remote_snapshot.progress` | 计数器，见下节 |

**不带 `refresh_remote` 读的是本地 `run.json` 记录**：`source:"local_record"`、`verified:false`，
warnings 提示"提交记录不代表当前仍在排队或运行"。拿它回答"还在跑吗"会答错。

`remote/query_status.py:status_script` 用 **workdir 匹配** `qstat -f` 的任务，不用任务名；
编号与工作目录不一致时抛错拒绝匹配。同一目录匹配到多个任务同样报"状态未知"。

### bader/elf 不适用远端刷新

`core/query.py:get_run` 对这两个阶段直接把 `refresh_status` 置为 `not_applicable`，附 warning
`no_pbs_calculation`（"此阶段为分析/绘图，不按独立 PBS 计算查询"），`remote_snapshot` 为 `None`，
`calculation.kind` 为 `analysis`。它们**没有 PBS 作业**：`run.json` 的 `job_id` 为 `null` 属正常。
判终态改看三样：`run.json` 的 `status == "completed"`、`state.json` 里该阶段的业务步
（bader 为 `bader`/`analysis`）均 `completed`、以及 `output/analysis/analysis-NNN/` 已产出。
实测 bader run 的 `run.json`：`status=completed`、`job_id=None`，`state.json` 业务步 `bader`/`analysis`
均 completed。

### chgdiff 三分支的记录是分开的

只有主身份 `combined` 有 `.run/logs/workflow/state.json`；`substrate` 与 `adsorbate` 各有自己的
`run.json`（含各自的 `job_id`）但**没有** `state.json`。所以查这两个分支时 `workflow` 读作
`status:"unknown"`、`checked_at:null`，而 `calculation` 字段照常有值（`refresh_remote=true` 可核实）。
这是该阶段的正常形状，不是记录缺失——判分支状态看 `calculation` 与 `run.json`，别拿
`workflow.status` 判断分支是否跑了。

## 计数器：离离子步与电子迭代

`remote/query_status.py:parse_progress` 给出：

| 字段 | 来源 | 含义 |
|---|---|---|
| `completed_ionic_steps` | OSZICAR 的 `N F= ... E0= ...` 行 | **已完成的离子步数**（ionic summary） |
| `ionic_step` | OUTCAR `Iteration N( M )` 的**外层 N** | 当前离子步号 |
| `electronic_iteration` | OSZICAR 的 `DAV:/RMM:/CG:/DMP:/DIIS:` 行 | 当前步内的电子迭代号 |
| `electronic_algorithm` | 同上 | 电子迭代算法名 |
| `last_ionic_free_energy_ev` | 最后一个 `E0=` | 最近离子步的自由能（eV） |

项目自带的单元测试 `linux/vasp/tests/test_progress_card.py` 固定了这套语义，其中两条直接点破易错处：

- `test_large_electronic_count_is_not_ionic_count`：OUTCAR `Iteration 1( 127)` → 离子步 1、
  电子迭代 127。**括号里的数可以远大于离子步数。**
- `test_ionic_summary_following_electronics_does_not_advance`：电子迭代行排在 ionic summary
  之后时，离子步数不随之前进。

**常见错误：拿 OSZICAR 的 `RMM:` 行数当离子步数。** 那是自旋分辨的电子迭代记录，
一个离子步内出现多次，计数远大于离子步数（实测某 run 中途 233 行 `RMM:` 对应 116 离子步）。
用它报进度会得到前后矛盾的数字。

### OUTCAR 头部的正确读法

```
--------------------------------------- Iteration    116(   4)  ---------------------------------------
```

- **外层 116 = 离子步号**
- 内层 4 = 该离子步内的电子迭代号（上限 = INCAR 的 `NELM`）

独立交叉验证：OUTCAR 里 `POSITION TOTAL-FORCE` 块数应等于离子步数。
实测一次完整收敛的 run：外层号唯一值个数 = 116、外层最大值 = 116、`POSITION TOTAL-FORCE` 块数 = 116、
内层最大值 = 100（= NELM）。三个数互证。

## 终态能量

读 `remote_snapshot.progress.last_ionic_free_energy_ev`（最近离子步自由能）；
需要 OUTCAR 末态的 `free energy TOTEN` 时另外读，并说明用的是哪一栏
（`energy without entropy`、`energy(sigma->0)` 是另外两栏）。

## 产物存在性：看文件清单，不从 INCAR 推断

**实测反例**：某 run 的 INCAR 里 `LCHARG` **未设置**（`core.incar.parse` 读出该键不存在），
但远端照样生成了 271,809,829 字节的 CHGCAR。

从 "LCHARG 没设" 推断 "不会有 CHGCAR" 会得出**错误**结论，并可能据此错误地中止重跑或
无谓重算。判断上游是否缺失，看 `remote_snapshot.files`（或 `vasp_check_results` 的文件清单）。

同理，`WAVECAR` 存在与否与 `LWAVE` tag 无必然联系。

## 读 INCAR 用 parse，不看原始文件

`core.incar.parse(path)` 按 `=` 切分、**先剥掉 `#` 之后的注释**，返回大写键的字典。
肉眼看原始文件会把模板里的注释行当成生效设置，例如：

```
#MAGMOM = 72*0.0 1*2.0      ← 模板里是注释，parse 后 MAGMOM 根本不存在
```

误判代价是真实的：曾据此以为"某分支只有 1 个原子却配了 73 个磁矩值，参数不匹配"，
而实际三份 INCAR 都没设 MAGMOM/ISPIN，VASP 按各自原子数自行处理，无不匹配问题。

同一条注释还有第二层影响：三分支的 INCAR 里 `ISPIN`/`MAGMOM` 均未设置，
意味着**三个分支都是非自旋极化计算**（与上游 OPT 的 `ISPIN = 2` 不同）。这不影响差分电荷的
自洽性（三体系同样设置），但决定差分图只含总电荷重排、不含自旋分辨信息——报告时要讲清楚。

## 工具选型：判据用 MCP/exec，细节用 exec

| 想知道 | 用什么 |
|---|---|
| 作业是否在跑、收敛没、致命错误没、产物齐不齐、计数器 | MCP `vasp_query_run(refresh_remote=true)`（或同实现的 CLI） |
| 账号整体 PBS 队列 | MCP `vasp_query_queue`（失败即 unknown，不是"没有作业"） |
| MCP 表达不了的远端文本：OSZICAR 尾行、任意 grep、远端目录清单 | `exec`（`server_sync.py exec`） |
| 本地产物清单与缺失项 | `vasp_check_results` |
| 结构、原子编号、输入哈希 | `vasp_check_structure` |

`exec` 用来**取文本**，不用来**下判据**：自己 grep 出来的收敛/步数没有 `verified` 标记、
没有回执语义，也无法区分"历史快照"与"实时结果"。曾因此连续报出互相矛盾的离子步数
（19 → 25 → 10 → 4），正确的做法始终是取项目自己的 `remote_snapshot.progress`。

## 巡检自动化的判据

轮询任务的 payload 应当：

- 调 `vasp_project_query__vasp_query_run` 且带 `refresh_remote=true`，读
  `calculation.status`/`normal_end`/`converged` 与 `remote_snapshot.fatal`/`progress`
- **不自己 grep OUTCAR 判收敛或数离子步**——自造判据没有回执语义
- 未到终态**保持安静**；收敛/失败/达到 NSW 上限才汇报
- 覆盖"已离开队列但未收敛"分支：用 OUTCAR 区分"达到 NSW 上限未收敛"（建议 `continue_from`
  新建续算 run）与"异常结束"（保留现场，不自动重提）
- 只读，不调用 start/resume/cancel；不修改现有调度或另开通道

## 汇报纪律

- 报告步数时给**两个来源**（`progress.completed_ionic_steps` + OUTCAR 外层号/POSITION 块数），
  或说明只有一个来源
- 区分**正常结束**/**离子收敛**/**失败**三项，不合并成"已完成"
- 明确标注实时（`verified:true`）还是历史（`verified:false`）
- 队列查询 unknown 时不说"没有运行任务"
- 产物只在本次产物存在、非空、归属正确时交付
- 卡片 plan 的"等待离子收敛 → 归档"只有**正常结束 + 离子收敛 + 本地 OUTCAR/CONTCAR 均非空**
  才算完成；提交完成不等于计算完成
- 卡片布局与发布的完整口径见 `calculation-monitoring` SKILL.md 第 8 步（含 `progress_card.py`
  **只服务 OPT**、计数以 plan 数组 completed 条数为准、保留既有布局只改写错字段三条）
