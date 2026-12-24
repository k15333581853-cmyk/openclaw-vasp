# 工作区与结果归属

默认工作区是本项目根目录的 workspaces，初始为空。没有将原 workspaces 链接、复制或绑定过来。
每个计算项目有 project.json 和 00_source、01_opt 至 08_cohp 等阶段；CHGDIFF/COHP 有明确分支。
每个 run 只显示 input/output；元数据为 .run/run.json，日志为 .run/logs。

project.json 记录项目身份、组成和远端路径；run 清单记录阶段、状态、来源、依赖、Job ID 等。后续计算必须明确来源。
源 CIF 放 00_source 或统一 CIF 输入区；原计算输入输出、图和分析报告归所属 run。通用工具和文档不进入 workspaces。

| 内容 | 相对 run 的位置 |
|---|---|
| Bader 分析 | output/analysis/analysis-NNN |
| DOS/Band 提取 | output/vaspkit/批次 |
| DOS/Band 图 | output/plots/dos 或 band/批次/plot-NNN |
| ELF/差分图 | output/vesta/原业务子目录 |
| COHP 曲线、数值与图 | 03_cohp 的 output/ |
| 调用与业务日志 | .run/logs/tools、analysis、vaspkit、plotting、vesta 等 |

远端原 PBS 仍按既有逻辑在 run 根部执行，派生数据和隐藏日志遵守原流程。远端默认基路径保留来源部署值；没有新建远端目录或提交计算。
新项目暂不提供旧数据迁移工具。需要读取旧结果时先明确只读来源；不要直接修改 old project.json 的 local_root 或把旧工作区设为新项目的默认可写目录。
测试可用 VASP_TEST_WORKSPACES_ROOT 只读选择来源数据，再复制必要文件到临时工作区执行分析；该变量不是生产工作区配置。

建模目录更新（2026-11-02）：新生成模型统一归项目根 models/<材料名>/run-NNN/{input,output,.run}，与 workspaces 并列。参考结构库保留原分组；具体路径、接口和迁移说明见 linux/docs/mcp/MODELING.md。历史说明中“新模型归通用结构库”的描述由此替代。

用户最新确认（2026-11-02，覆盖此前项目根 models 方案）：建模数据统一放 workspaces/00_models/<材料名>/run-NNN/{input,output,.run}，00_ 前缀便于在工作区目录列表中置顶；计算项目与 00_models 同级。00_models 不作为计算项目，不创建 project.json。工具/测试/通用说明仍在 linux，参考 CIF 分组和私有配置位置不变。
