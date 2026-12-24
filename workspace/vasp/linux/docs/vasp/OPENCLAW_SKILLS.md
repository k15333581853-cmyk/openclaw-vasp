# OpenClaw / MiniMax 科研 Skill 第一版

日期：2026-10-25。目标为 OpenClaw 当前模型理解科研请求后调用本项目工具；保留既有科研流程、模板、参数、分析和图像规则。本文说明实际新增内容与验证边界，不等于远端科学计算验收。

## 目录与业务

项目根 `skills/` 下按业务平行分类；分类目录不放 SKILL.md，以免遮挡子目录发现。每个小工作流独立目录，名称按功能命名，后续新增业务可继续增加平行分类或同类工作流。

| 科研 Skill | 位置（相对 skills/） |
|---|---|
| OPT 结构优化与末态续算 | scientific/opt-structure-optimization/SKILL.md |
| Static 静态自洽 | scientific/static-self-consistent-calculation/SKILL.md |
| Bader 电荷处理与分析 | scientific/bader-charge-analysis/SKILL.md |
| CHGDIFF 三体系差分 | scientific/chgdiff-charge-density-difference/SKILL.md |
| DOS 计算、提取、绘图 | scientific/dos-density-of-states/SKILL.md |
| Band 计算、211 提取、绘图 | scientific/band-structure/SKILL.md |
| ELF 原生二维切片 | scientific/elf-electron-localization/SKILL.md |
| COHP 两次单点与 LOBSTER | scientific/cohp-bonding-analysis/SKILL.md |

公共 Skill 分别为 `common/{project-provenance,task-management,query,structure-result-diagnosis,result-postprocessing,runtime-support}/SKILL.md`。

公共执行约定见 [execution-contract.md](../../../skills/common/project-provenance/references/execution-contract.md)，调用协议见 [call-protocol.md](../../../skills/common/task-management/references/call-protocol.md)。各科研 Skill 链接到它们，公共规则只维护一处。

## 实际调用路径

```text
用户科研请求
  → OpenClaw / MiniMax 读取对应 Skill
  → 查询真实项目、来源、run 与批次
  → 已连接的 Query / Analysis MCP
    或本项目配套 JSON 脚本
      → 原查询、受限分析、公共工作流及阶段函数
      → 本机后台 / 远端 PBS / Bader / VESTA 等原有业务
  → 核验状态、回执与产物
```

新增 [vasp_workflow.py](../../../skills/common/task-management/scripts/vasp_workflow.py) 仅作为 Skill 配套调用适配：固定目标与来源、验证阶段选项、转交现有函数，并返回 JSON。它不调用模型，不启动独立终端 Agent，不提供任意 shell、输出路径或可随意修改的计算参数，不新增计算 MCP。

- plan 本地检查，不联网、不占编号；start 包含准备及启动，只执行一次。
- DOS requests 在创建新 run 前通过既有选择验证，再转为 runner 需要的格式。
- Bader 固定用户指定 combined 来源，使用既有 run/workflow/actions，绕过旧 prepare 的自动最新来源；没有修改旧 CLI 或 Bader 算法。
- status 复用原查询，并可补充本地 worker 存活及 COHP progress；resume/cancel 只处理明确有记录的 workflow。
- analysis 转交原受限 operations.execute；未连接 MCP 也可在宿主授权范围内使用相同实现。
- 写失败可能已有部分产物，Skill 要求先查现场，不盲目重复启动。

没有新增 standalone prepare、提交既有 prepared run 或通用强制同步接口，也没有给旧底层的全部并发、断网和故障路径作新增保证。

## OpenClaw 静态发现

本机 CLI 版本为 `2026.9.3`。在本项目 cwd 执行只读 `openclaw skills list --json`，返回 workspaceDir 为本项目；14 项全部为 `source=openclaw-workspace`、`eligible=true`、未禁用且未被 allowlist 阻挡。无需把目录扁平化，也未修改 OpenClaw 配置或客户端注册。

递归分类、技能可见性及会话快照的机制参考 [OpenClaw Skills](https://docs.openclaw.ai/tools/skills)；宿主执行与进程接口参考 [Exec](https://docs.openclaw.ai/tools/exec)。实际以本机版本及工具 schema 为准。现有会话是否刷新到新文件仍需在对应会话核对；静态发现不证明 MiniMax 已实际读取或执行。

## 本轮验证

| 项目 | 结果与范围 |
|---|---|
| Skill 格式 | 14 项通过 skill-creator quick_validate；使用已有系统 Python/PyYAML，未为此改项目依赖 |
| 文档引用与 JSON 示例 | 本套 Skill 的相对文件链接无缺失；27 段 JSON 示例可解析 |
| 配套脚本新增测试 | 17 项通过；临时项目/结构，远端调用和启动使用 mock |
| 完整 unittest 回归 | 251 项通过，含新增 17 项；约 3.7 秒 |
| OpenClaw 静态发现 | 本工作区 14 项全部可见且 eligible |
| capabilities 实际脚本调用 | stdin/stdout JSON 正常，不连接服务器、不调用模型 |

新增测试覆盖本地计划只读、CIF/项目不匹配拒绝、来源缺失拒绝、七种来源型阶段计划、DOS 选择转换、越界选择、远端未知拒绝启动、显式来源传递、Bader 不选最新且不覆盖、无 workflow 拒绝恢复、已完成取消无操作、多分支锚点、受限分析委托及 JSON 错误回执。

完整回归仍出现既有 COHP `process.lock` 未关闭的 ResourceWarning；测试成功不消除此警告，本轮未扩大修改原计算代码。

没有进行付费 MiniMax 请求、真实服务器连接、PBS 提交/取消/恢复、真实远端提取或新的 VASP/LOBSTER/Bader 科学计算。生产 workspaces 仍为空；未复制旧数据或凭据。图形能力沿用原实现，本轮没有重新做真实图像验收。

## 交互示例

后续在目标 OpenClaw 会话中可自然描述“查询当前项目和服务器队列”“从明确优化来源做静态计算”“对指定 DOS 批次重绘 -2 到 2 eV”等。示例只是验证意图类型，不是本轮计算授权；实际项目、来源和所需连接配置必须存在。

用户可显式选择具体 Skill，也可依描述自动匹配。MiniMax 模型配置属于 OpenClaw，不要求再填写独立终端 Agent 的模型 Key。持续通知需用户要求、真实调度工具及明确目的地，本轮未设置任何调度或消息发送。
