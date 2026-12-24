# 计算与后处理使用

所有示例均在新项目根目录执行。先按 [部署说明](../server/LOCAL_SETUP.md) 配好环境及明确的凭据；本项目 workspaces 初始为空。

## 八阶段入口

| 业务 | 本项目命令 | 原有业务终点 |
|---|---|---|
| OPT | `./linux/bin/s_vasp_go` | 优化、收敛检查、归档 |
| Static | `./linux/bin/s_vasp_static` | 静态自洽与归档 |
| Bader | `./linux/bin/s_vasp_bader` | 全元素基础统计及补充分析 |
| CHGDIFF | `./linux/bin/s_vasp_chgdiff` | 三体系差分和 VESTA 原生图 |
| DOS | `./linux/bin/s_vasp_dos` | 计算、提取、分类绘图 |
| Band | `./linux/bin/s_vasp_band` | 能带、211 提取和绘图 |
| ELF | `./linux/bin/s_vasp_elf` | 复用指定 ELFCAR、原生二维切片 |
| COHP | `./linux/bin/s_vasp_cohp` | 两次单点、LOBSTER、提取和绘图 |

除 OPT 可引导源 CIF 外，多数入口接已有 project_id，例如 `./linux/bin/s_vasp_dos Pd`。可先用 `--help` 确认实际参数；不要把文件名当项目名。
主菜单沿用一键、进度、原流程恢复、已有结果处理、高级分步和取消保留数据。并非必须依次运行全部阶段。后台流程依赖本机开机联网。
旧 CLI 部分菜单会引导选择可用/最新来源，这是原交互行为；明确已有 run 的 Agent 工具仍要求清晰目标，不能因此宣称所有菜单都已完成无歧义改造。

## 依赖关系

源 CIF → OPT 的 CONTCAR → Static 的结构和 CHGCAR → DOS/Band。
CHGDIFF 使用完整体系/基底/吸附物三体系；Bader 复用相应电荷文件；ELF 复用指定完整体系 ELFCAR，不新提交 VASP。
COHP 是独立三分支：第一次单点 → NBANDS 翻倍的第二次单点 → LOBSTER。
具体来源以 project/run 元数据为准，不按相同 run 编号猜测。

## 已有结果与绘图

DOS 菜单已有结果入口可追加 111/113/114/115 提取，或对明确批次重新出图。
111 为总 DOS；113 按元素分别统计；114 将所选原子/元素合计；115 对各组原子/元素的指定轨道提取。元素和轨道输入不区分大小写。
近费米默认 −3～3 eV，并保留完整范围图；文件名标注实际范围。已有图保留，新图使用顺序 plot-NNN 目录。114 的轨道、s/p/d、自旋分图和数据分类沿用原实现。
Band 已有结果入口支持追加 211 提取和重绘；原生 UP/DW 数据、标签和来源保留。
DOS/Band/COHP 实际调用本项目 Matplotlib MCP。ELF/CHGDIFF 使用 VESTA 原生出图，不替换科学计算或重采样网格。

Bader 每次分析保留所有元素基础统计，原子、元素、距离或最近 N 个原子作为补充；周期性距离邻近不等于确认成键。
COHP 图使用实际 COHPCAR 曲线和 ICOHPLIST 数值，保留原子对与能量范围。

## 查询

```bash
./linux/bin/s_vasp_query projects
./linux/bin/s_vasp_query runs Pd --stage dos
./linux/bin/s_vasp_query run Pd band run-001
./linux/bin/s_vasp_query results Pd dos run-001
./linux/bin/s_vasp_query run Pd chgdiff run-001 --component combined
```

默认读取本地历史状态；`run` 子命令可显式加 `--refresh-remote`。队列实时查询由查询 MCP 的 vasp_query_queue 提供。
历史 completed 不等于刚核实；远端失败返回 unknown。归档、日志和顺序编号规则见 [工作区说明](WORKSPACES.md)。
独立 Agent 用法见 [AGENT.md](AGENT.md)，接口见 [MCP](../mcp/USAGE.md)。
