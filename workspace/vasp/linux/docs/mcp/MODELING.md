# Linux 建模 MCP

## 结果位置

新模型：项目 workspaces/00_workspaces/00_models/<材料名>/run-NNN/{input,output,.run}，与计算 workspaces 并列。
例如 workspaces/00_models/Mn-demo/run-001/output/POSCAR、Mn-demo.cif、preview.png。
input/source.POSCAR 保存所选来源快照，.run/run.json 记录 UUID、材料名、run、参数、来源和哈希；日志归 .run/logs。
同材料继续创建会分配 run-002 等，不覆盖 run-001；并发分配通过锁串行保护。
参考结构库仍为 ~/.local/share/vasp-research-agent/structures，两个 CIF 分组不动。查询同时检索参考结构和本项目模型，UUID 读取兼容迁移前的原编号。

## 调用

启动入口 linux/bin/vasp-modeling-mcp；注册名称 structure-modeling。工具共 7 个：structure_library_search、structure_get、structure_import、structure_create_atom、structure_transform、materials_project_search、materials_project_fetch。
创建工具的 name 请填材料标签，例如 Mn-demo、Ag-demo、Pd-atom；服务用它作为目录名。含描述或不适合作为标签的名称会从元素组成生成安全名称，并在回执中返回 material_name/run_id/outputs。不得猜测输出路径，应使用回执路径。
先查询并明确结构 UUID，再选择来源 POSCAR 从 1 起始的原子编号操作。建模工具提供超胞、替换、空位和晶胞转换，不进行优化或 VASP 计算。
指定 MODELING_OUTPUT_ROOT 可改变模型根，服务默认按自身项目根定位；STRUCTURE_LIBRARY_ROOT 仅控制参考库，不能改变新模型输出根。
MP 密钥优先 MP_API_KEY，否则读取 MP_API_KEY_FILE 或 ~/.config/vasp-research-agent/mp-api-key（600）。不读取旧项目私有配置，不输出密钥。

## 使用模型计算

必须选定 workspaces/00_models/<材料>/run-NNN 的具体输出，将 POSCAR 复制到独立计算 run/input，并记录结构编号、材料/run、原文件哈希。不默认最新，不自动提交，不沿用不适用的二维设置；原项目停止围栏和阶段规则不变。

## 部署与测试

代码 linux/vasp/core/modeling/；MCP 入口、锁定依赖与独立环境 linux/mcp/modeling/；注册示例 linux/mcp/config/modeling.example.json。

```bash
uv venv linux/mcp/modeling/.venv
uv pip install --python linux/mcp/modeling/.venv/bin/python -r linux/mcp/modeling/requirements.lock.txt
linux/mcp/modeling/.venv/bin/python -m unittest discover -s linux/vasp/tests -p test_modeling.py -v
linux/mcp/modeling/.venv/bin/python linux/mcp/modeling/stdio_check.py
```

OpenClaw 注册已在用户主机完成。修改服务代码后使用 openclaw mcp reload 使下一轮重新加载，勿覆盖全局注册。通用配置示例不是 OpenClaw 主配置格式。


结构检查不代表已优化/科学验收。POSCAR 不保存氧化态，完整氧化态留 JSON/CIF。晶胞标准化拒绝含逐原子属性的输入。待核查 cubic_llzo.cif 不自动修复。预览包含周期邻居，二维共面结构显示面内周期延展与原胞边界；其他结构显示跨边界近邻。连线依据共价半径和距离，仅为几何近邻提示，不代表严格化学键判断。所有重复仅用于展示，不写入 CIF/POSCAR。

预览视角更新（2026-11-02）：共面且面内跨两个晶胞方向连接的结构自动俯视，非共面/吸附及其他结构保留 3D。共面阈值为沿面法向原子跨度小于 0.15 Å；此为显示启发式，不作为材料类型科学判断。周期延展及近邻线只用于显示，结构文件不变。已有 Mn/Ag 预览不批量重绘；两个碳候选已更新。

用户确认的 MP 候选选择规则（2026-11-02）：不得为了比较候选而一次下载/入库多个 CIF。检索存在歧义时，先列出候选及结构预览让用户选择；用户选定后仅调用 materials_project_fetch 获取该一个编号。候选预览可读取结构数据作临时渲染，但不得生成多个正式模型 run 或导出候选 CIF/POSCAR；当前如缺少候选预览能力，应明确说明并提供可访问的候选页面供选择，不能用批量正式下载代替。唯一且明确匹配用户目标时才直接获取单个结构。

建模查询新鲜度规则（2026-11-02）：历史对话中的结构编号、文件路径和下载成功声明不能证明当前仍存在。必须以本轮 MCP 查询结果为准；未返回的历史条目不得补进现存清单，引用某个模型前须 structure_get 实时确认。用户明确要求从 MP 下载时必须 materials_project_search，不得以本地结构库命中代替 MP 检索或宣称本轮已下载。用户说重新测试时不沿用上一轮下载结论。多个不确定候选先展示候选并等待用户选择，仅获取一个选定编号。

预览来源规则（2026-11-02）：禁止搜索 .archive 或使用已删除模型的备份图片冒充当前候选。MP 候选比较使用 materials_project_preview(material_id)，仅获取结构数据并生成新预览，不导出 CIF/POSCAR、不创建模型 run。当前库预览使用 structure_preview(structure_id)，缺失即报告缺失。显示工具本轮返回的 preview 路径，勿从旧对话猜路径。预览图片在用户状态目录 modeling-previews，非项目根临时文件夹。用户选择后才 materials_project_fetch 一个编号。

MP 正式保存必须分两轮（2026-11-02）：第一轮 search + materials_project_preview，展示本轮 preview 并结束回答等待用户。用户之后明确选定一个，第二轮 fetch(material_id,name,preview_id,user_confirmed=True)。初始“下载某材料”不等于已选择；不得自行填写确认参数。无预览或未确认返回 needs_selection，不生成正式模型。同一预览重复确认返回原模型，不重复新建。预览与最终结构哈希不一致须重新预览。参数检查不替代 Agent 对真实用户选择的核实。

候选预览交付规则（2026-11-02）：materials_project_preview/structure_preview 同时返回 MCP 原生 image 内容及结构化 preview_id/路径。必须在回答中逐一展示本轮候选图片并标注编号，不得只写“预览如下”却不给图。若当前渠道未自动显示 image，应调用 view_image 读取工具本轮返回的 preview 绝对路径，或用渠道支持的图片附件；仍不能显示则明确报展示失败，不能声称用户已看过。不要仅按 c 值或预览可见球数断言结构优劣或适合吸附；展示范围不等于原胞原子数。

用户可见预览附件规则（2026-11-02）：MCP image/view_image 仅代表模型看到了图，不代表图片已交付用户；Control UI 历史可能显示“已省略”。候选预览必须在最终回复附图。网页最终回复使用独立纯文本行 MEDIA:<工具本轮返回的 mediaUrl 绝对路径>，不要加反引号、代码块或混入句子；普通 Markdown 图片语法在此界面默认不转附件。支持结构化交付的渠道使用 mediaUrl/mediaUrls。不得仅描述“图中显示”或只返回图片路径。预览现在保存到 ~/.openclaw/media/modeling-previews（媒体缓存），不创建模型 run/CIF。若渠道未能附图，要明确交付失败，不让用户对未展示图做选择。

正式建模发布规则（2026-11-02）：标准分子（如 H2O）优先 structure_create_molecule，使用 ASE 已有几何生成并先检查再发布。不得手写错误坐标后连续调用 structure_import 试错；草稿与调试放 ~/.local/state/vasp-research-agent/modeling-drafts，检查键长/键角/原子数/晶胞后只发布最终版本。structure_import 是正式入库操作，不是草稿验算。相同内容导入或相同分子参数重复调用应复用既有模型，不新增 run。常规孤立中性水分子入库检查 O-H 0.88–1.08 Å、H-O-H 99–110°，只作初始几何检查，不替代优化或涵盖离子/激发态/凝聚态。真实参数修改才新建版本；故障不以修改科学参数盲重试。

预览样式最新规则（2026-11-02）：来源模型 .run/run.json 的 preview_style 优先继承（视角、配色、晶胞与坐标轴范围策略、周期显示方式），派生模型回执记录实际样式。无明确来源样式时优先三维；仅共面、面内周期连接且自动判定为小原胞（原子数不超过12且 primitive 不再减少）的二维模型使用周期俯视图，这只是显示启发式。二维超胞、吸附及其他模型默认三维。三维默认采用用户认可的 Mn-demo 完整晶胞散点样式，不添加虚假的 z 方向原子或以真空高度声称实际结构厚度。预览修改不修改科学结构。重新按某模型建立其他元素模型应调用 structure_transform，不得只重绘旧图冒充重建。禁止另写临时绘图脚本绕过统一预览代码。

已有模型查询预览（2026-11-02 更新）：structure_preview(structure_id, redraw=False) 默认校验并返回模型 output/preview.png，preview_reused=True、preview_generated=False，不创建缓存目录。仅缺图或用户明确要求 redraw=True 时调用统一绘图生成缓存预览。其余结构文件校验失败仍拒绝；不读取归档，不修改结构或新建模型 run。MP 候选预览与两轮确认规则保持不变。