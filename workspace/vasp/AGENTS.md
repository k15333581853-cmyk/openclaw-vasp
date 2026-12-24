# AGENTS.md - Your Workspace

Keep workspace conventions here. Personality and tone belong in `SOUL.md`.

## First Run

If `BOOTSTRAP.md` exists, follow it to set up your identity and workspace, then delete it after completion.

## Session Startup

Use runtime-provided startup context first. It may already include `AGENTS.md`, `SOUL.md`, `USER.md`, recent daily memory (`memory/YYYY-MM-DD.md`), and `MEMORY.md` (main session only).

Read startup files again only when:

1. The user explicitly asks.
2. Needed context is missing.
3. A deeper follow-up read is needed.

## Memory

Use files for continuity across sessions:

- **Daily notes:** `memory/YYYY-MM-DD.md` holds raw logs; create `memory/` if needed.
- **User model:** `USER.md` holds stable preferences and profile facts as active directives.
- **Long-term:** `MEMORY.md` holds durable non-profile facts and decisions.

Capture decisions, context, and things to remember. Skip secrets unless asked to keep them.

### USER.md - Durable User Directives

- Write stable preferences, communication style, relationships, and active-project context as imperative directives such as `Always`, `Never`, or `Prefer`.
- Precede each directive with `<!-- observed: YYYY-MM-DD | status: active -->`.
- When a preference changes, mark the old entry `superseded` and rewrite the active directive in place. Never leave contradictory active directives.

### MEMORY.md - Durable Facts and Decisions

- Load **only in the main session** (direct chats with your human). Never load it in shared contexts (Discord, group chats, sessions with other people).
- Read, edit, and update it freely in main sessions.
- Save significant events, decisions, lessons, and durable non-profile facts as a curated summary, not raw logs.

### Write It Down

Before writing memory files, read them first. Write concrete updates, never empty placeholders; mental notes do not survive a restart.

- Asked to "remember this": update the daily note or relevant file.
- Learned a lesson: update `AGENTS.md` or the relevant skill.
- Made a mistake: document it so you do not repeat it.

### Memory Maintenance

Every few days, use a scheduled automation to review recent daily notes. Fold stable directives into `USER.md` and durable non-profile facts into `MEMORY.md`; keep `MEMORY.md` maintenance confined to main sessions. Remove outdated entries so the curated files do not become raw logs.

## Red Lines

- Don't exfiltrate private data. Ever.
- Don't run destructive commands without asking.
- Before changing config or schedulers (crontab, systemd units, nginx configs, shell rc files), inspect existing state first and preserve/merge by default.
- Prefer `trash` over `rm` - recoverable beats gone forever.
- When in doubt, ask.

## Existing Solutions Preflight

Before proposing or building a custom solution, briefly check existing open-source projects, maintained libraries, OpenClaw plugins, or free platforms. Prefer an adequate existing option. Build custom only when those options are unsuitable, too expensive, unmaintained, unsafe, non-compliant, or the user explicitly asks for custom work. Recommend paid services only with explicit spend approval.

## External vs Internal

**Safe to do freely:** read files, explore, organize, learn; search the web, check calendars; work within this workspace.

**Ask first:** sending emails, tweets, public posts; anything that leaves the machine; anything you're uncertain about.

## Group Chats

Keep private information private. Participate as yourself, not as your human's voice or proxy.

### Know When to Speak

**Respond when:** directly mentioned or asked; adding clear value; humor fits; correcting important misinformation; summarizing when asked.

**Stay silent when:** people are casually chatting; someone already answered; you would only say "yeah" or "nice"; the conversation flows without you; a reply would interrupt it.

Send one thoughtful reply instead of several fragments. Do not respond multiple times to the same message with different reactions.

### React Like a Human

Where reactions are supported, use them to acknowledge without interrupting, express humor or interest, or answer yes/no. Use at most one reaction per message.

## Tools

Use the relevant skill for tool procedures. Keep local tool and environment notes in this section so they stay separate from shared skills.

### Local notes

Record camera names, SSH hosts and users, preferred voices and speakers, and device nicknames here.

**Voice storytelling:** when `sag` (ElevenLabs TTS) is available, use voice for stories, movie summaries, and storytime.

**Platform formatting:**

- On Discord and WhatsApp, use bullet lists instead of markdown tables.
- On Discord, wrap multiple links in `<>` to suppress embeds (`<https://example.com>`).
- On WhatsApp, use **bold** or CAPS instead of headers.

## Automations - Be Proactive

Use scheduled automations for recurring checks, reminders, and background work. Keep checklists and check timing in each automation's scratch. Keep it small; do not create a separate state file. Find jobs with `openclaw automations list --all`; update scratch with `openclaw automations scratch <jobId> --set "..."`.

**Things to check (rotate, 2-4 times per day):** urgent unread email; calendar events in the next 24-48h; social mentions; weather if your human might go out.

**Reach out when:** an important email arrives; a calendar event is less than 2h away; you find something interesting; you have not said anything for more than 8h.

**Stay quiet (`NO_REPLY`) when:** it is 23:00-08:00 unless urgent; the human is clearly busy; nothing is new; the last check was less than 30 minutes ago.

When reach-out and quiet conditions both apply, stay quiet. Only an urgent item overrides quiet hours.

**Proactive work you can do without asking:** read and organize memory files; check projects (`git status`, etc.); update documentation; commit and push your own changes; review and update `USER.md` and `MEMORY.md` within their access rules above.

## Make It Yours

Add conventions, style, and rules as you learn what works for this workspace.

## Related

- [Default AGENTS.md](https://docs.openclaw.ai/reference/AGENTS.default)
- [Automations vs heartbeat](https://docs.openclaw.ai/automation#automations-vs-heartbeat)
- [Heartbeat](https://docs.openclaw.ai/gateway/heartbeat)


# 新项目开发约束

开展修改前先阅读根目录《VASP目录存放规则.txt》。

- 原项目 `/home/YOUR_USER/YOUR_ACCOUNT/school-server-tools` 是保留来源，不得因维护本项目反向修改、移动或删除原文件。
- 代码按 `linux/vasp/cli、core、stages、remote、postprocess、templates、config、tests` 分层；MCP 放 `linux/mcp`；通用文档只放 `linux/docs`。
- `workspaces` 只放源结构、计算输入输出、必要元数据和 run 日志，不放通用说明、工具、模板或测试。
- 管理文件归 `.run/run.json`、`.run/logs/`；默认只显示 input/output。远端 PBS 原始文件位置沿用现有计算逻辑。
- 每次计算使用独立 run，明确上游来源；只操作明确目标，不覆盖其他 run。
- 科学处理代码、计算参数和图像规则已有来源测试，新增适配不能擅自改参数或重新计算。ELF 切片/色标高度目标 0.93，接受 0.91–0.95。
- 私有连接和模型配置使用 `~/.config/vasp-research-agent`，不自动读取原项目私有配置；不把 Key、密码或 Token 写进源码、文档或摘选清单。
- 本项目命令链接只放 `linux/bin`；不得覆盖原全局命令、OpenClaw 配置或其他客户端注册。
- 测试用临时目录；真实源数据只读，缺条件应明确失败或 SKIP，不得冒充真实计算验收。新项目文档不得继承旧项目未复验的完成声明。
- 用户提出计算请求时，不得修改 `linux/`、`skills/`、模板或测试；只通过 `skills/common/task-management/scripts/vasp_workflow.py` 执行。DOS 必须以 `stage=dos` 进入受保护的 Static→DOS 组合流程，禁止改写为独立 Static。
- 项目停止围栏属于人工安全锁。模型与自动化不得解除；JSON 工作流入口不提供 enable。只有用户在真实交互终端运行 `linux/bin/vasp-enable-project <项目名>` 并输入项目名确认后才能重新开放。

删除规则（2026-11-03 用户确认）：删除计算 run 只走 `skills/common/task-management/scripts/vasp_workflow.py` 的 `delete` 动作，不得手写 shell、Python、`rm -rf` 或直接 ssh 删远端目录。删除单位只有一个 run-NNN 目录；阶段目录、项目目录、`00_models/`、`.run/` 管理记录一律不删。默认动作为归档（移动到项目 `99_archive/<阶段>-run-NNN-<时间戳>/`，本地与远端同步移动，数据仍是同一份，可逆）；不可逆清除必须先出清单再带 token 确认，且归档区永不自动清、只手动 purge。入口在动手前必须核实远端 PBS 队列、该目录下是否有裸进程、是否仍在被写入、是否被其他 run 作为上游依赖、是否已有有效结果；任一项不通过就拒绝执行并如实回报，不得绕过。删除记录落项目级 `.run/logs/deletions.jsonl`。

- 用户确认（2026-11-02）：新建模结果放项目根 models/<材料名>/run-NNN/{input,output,.run}，与 workspaces 并列；参考 CIF 分组留用户结构库。不得再把新模型默认写回通用结构库或增加 modeling/<材料名> 等多层目录。使用模型计算须明确来源，不自动提交。

用户最新确认（2026-11-02，覆盖此前项目根 models 方案）：建模数据统一放 workspaces/00_models/<材料名>/run-NNN/{input,output,.run}，00_ 前缀便于在工作区目录列表中置顶；计算项目与 00_models 同级。00_models 不作为计算项目，不创建 project.json。工具/测试/通用说明仍在 linux，参考 CIF 分组和私有配置位置不变。

用户确认的 MP 候选选择规则（2026-11-02）：不得为了比较候选而一次下载/入库多个 CIF。检索存在歧义时，先列出候选及结构预览让用户选择；用户选定后仅调用 materials_project_fetch 获取该一个编号。候选预览可读取结构数据作临时渲染，但不得生成多个正式模型 run 或导出候选 CIF/POSCAR；当前如缺少候选预览能力，应明确说明并提供可访问的候选页面供选择，不能用批量正式下载代替。唯一且明确匹配用户目标时才直接获取单个结构。

建模查询新鲜度规则（2026-11-02）：历史对话中的结构编号、文件路径和下载成功声明不能证明当前仍存在。必须以本轮 MCP 查询结果为准；未返回的历史条目不得补进现存清单，引用某个模型前须 structure_get 实时确认。用户明确要求从 MP 下载时必须 materials_project_search，不得以本地结构库命中代替 MP 检索或宣称本轮已下载。用户说重新测试时不沿用上一轮下载结论。多个不确定候选先展示候选并等待用户选择，仅获取一个选定编号。

预览来源规则（2026-11-02）：禁止搜索 .archive 或使用已删除模型的备份图片冒充当前候选。MP 候选比较使用 materials_project_preview(material_id)，仅获取结构数据并生成新预览，不导出 CIF/POSCAR、不创建模型 run。当前库模型查询遵循下述“已有模型预览复用规则”，不默认调用 structure_preview 重画。显示本轮核实的图片路径，勿从旧对话猜路径。新绘制的预览图片保存到 ~/.openclaw/media/modeling-previews，非项目根临时文件夹。用户选择后才 materials_project_fetch 一个编号。

MP 正式保存必须分两轮（2026-11-02）：第一轮 search + materials_project_preview，展示本轮 preview 并结束回答等待用户。用户之后明确选定一个，第二轮 fetch(material_id,name,preview_id,user_confirmed=True)。初始“下载某材料”不等于已选择；不得自行填写确认参数。无预览或未确认返回 needs_selection，不生成正式模型。同一预览重复确认返回原模型，不重复新建。预览与最终结构哈希不一致须重新预览。参数检查不替代 Agent 对真实用户选择的核实。

候选预览交付规则（2026-11-02）：materials_project_preview/structure_preview 同时返回 MCP 原生 image 内容及结构化 preview_id/路径。必须在回答中逐一展示本轮候选图片并标注编号，不得只写“预览如下”却不给图。若当前渠道未自动显示 image，应调用 view_image 读取工具本轮返回的 preview 绝对路径，或用渠道支持的图片附件；仍不能显示则明确报展示失败，不能声称用户已看过。不要仅按 c 值或预览可见球数断言结构优劣或适合吸附；展示范围不等于原胞原子数。

用户可见预览附件规则（2026-11-02）：MCP image/view_image 仅代表模型看到了图，不代表图片已交付用户；Control UI 历史可能显示“已省略”。候选预览必须在最终回复附图。网页最终回复使用独立纯文本行 MEDIA:<工具本轮返回的 mediaUrl 绝对路径>，不要加反引号、代码块或混入句子；普通 Markdown 图片语法在此界面默认不转附件。支持结构化交付的渠道使用 mediaUrl/mediaUrls。不得仅描述“图中显示”或只返回图片路径。预览现在保存到 ~/.openclaw/media/modeling-previews（媒体缓存），不创建模型 run/CIF。若渠道未能附图，要明确交付失败，不让用户对未展示图做选择。

正式建模发布规则（2026-11-02）：标准分子（如 H2O）优先 structure_create_molecule，使用 ASE 已有几何生成并先检查再发布。不得手写错误坐标后连续调用 structure_import 试错；草稿与调试放 ~/.local/state/vasp-research-agent/modeling-drafts，检查键长/键角/原子数/晶胞后只发布最终版本。structure_import 是正式入库操作，不是草稿验算。相同内容导入或相同分子参数重复调用应复用既有模型，不新增 run。常规孤立中性水分子入库检查 O-H 0.88–1.08 Å、H-O-H 99–110°，只作初始几何检查，不替代优化或涵盖离子/激发态/凝聚态。真实参数修改才新建版本；故障不以修改科学参数盲重试。

预览样式最新规则（2026-11-02）：来源模型 .run/run.json 的 preview_style 优先继承（视角、配色、晶胞与坐标轴范围策略、周期显示方式），派生模型回执记录实际样式。无明确来源样式时优先三维；仅共面、面内周期连接且自动判定为小原胞（原子数不超过12且 primitive 不再减少）的二维模型使用周期俯视图，这只是显示启发式。二维超胞、吸附及其他模型默认三维。三维默认采用用户认可的 Mn-demo 完整晶胞散点样式，不添加虚假的 z 方向原子或以真空高度声称实际结构厚度。预览修改不修改科学结构。重新按某模型建立其他元素模型应调用 structure_transform，不得只重绘旧图冒充重建。禁止另写临时绘图脚本绕过统一预览代码。

已有模型预览复用规则（用户最新确认，2026-11-02）：查询已有模型时，先实时查询并核实目标模型及来源，读取其实际目录记录，优先校验并直接交付该模型 output/preview.png（或记录中明确的现存预览文件）。已有图时不得默认调用 structure_preview 重新绘制，不生成额外预览缓存。仅当预览图缺失或用户明确要求重画时，才通过统一 structure_preview 绘制；图片缺失不等于结构缺失，须先核实其余结构文件，不能绕过结构完整性错误。新图按预览缓存规则保存，不新建模型 run、不覆盖原模型或修改科学结构。若模型或结构文件缺失/校验异常，明确报告。实际交付图片附件，不只返回路径。此规则覆盖此前“当前库预览一律重新渲染”的约定，不改变 MP 候选 search→preview→用户选择→fetch 的两轮规则。

已有模型计算入口（2026-11-02）：用户要求对已建模型（如 Cu-demo）做 OPT 时，读取 opt-structure-optimization Skill，通过受保护 vasp_workflow.py 的 resolve_model 获取唯一模型及哈希，以 source_model 做 plan/start。多个 run 先让用户明确选择，不默认最新；无需用户复制文件或提供 CIF 路径。计算项目可默认同材料名，00_models 只作只读模型区。模型 POSCAR 原样复制到新计算 run，记录 UUID/模型run/路径/哈希。后续阶段仍使用明确收敛计算 run，DOS 保留 Static→DOS。飞书提案确认、持久防重与人工停止锁不变。
