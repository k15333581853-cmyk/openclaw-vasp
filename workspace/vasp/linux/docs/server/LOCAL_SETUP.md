# 环境与私有配置

## 建立环境

在项目根目录运行 `bash linux/install.sh`。要求本机有 Python、uv；原生图形辅助还需要 C 编译器、pkg-config、libpng 开发库，以及 VESTA 的运行环境。
脚本建立根 .venv、Matplotlib .venv、VESTA .venv，并将 VESTA 包安装到新服务环境。
各 requirements.txt 是本次已测源环境的精确版本快照。环境重新建立，不复制含绝对路径的旧 .venv，不修改原环境。

命令只放本项目 `linux/bin`。使用 `./linux/bin/s_vasp_dos ...` 等明确路径；旧裸命令仍可能属于原项目。
`linux/deploy-local.py uninstall` 仅移除本项目自己创建的命令链接，不删除环境、数据或配置。

## 连接学校服务器

实际文件为 `~/.config/vasp-research-agent/server_config.json`。源码只保留 `linux/server_config.example.json` 占位模板。
按自己的 JumpServer、账号、SSH 密钥和目标服务器信息填写，文件权限设为 0600，目录设为 0700。原项目的私有连接文件不自动复制，也不会自动加载。
当前代码支持原有 SSH 菜单和 api_token 两条连接路径；字段含义以 server_sync.py 与 jumpserver_api.py 的实际实现为准。
需要复用原配置时，应由用户明确选择凭据来源；本次没有复制、修改或显示原配置内容。

## 模型配置

默认 `linux/vasp/config/agent.json` 不含服务地址、模型或 Key。用户配置为 `~/.config/vasp-research-agent/agent.json`。
可配置 base_url、model、api_key_file 等同名字段；Key 文件必须为普通文件、权限 0600，不能放源码中。
也可用 VASP_AGENT_BASE_URL、VASP_AGENT_MODEL、VASP_AGENT_API_KEY 环境变量。
`extraction_validated` 默认 false，本次本地图形验收不自动开放真实远端提取。

## VESTA

软件和本机运行库仍使用既有外部安装；源码复制不包含 VESTA 二进制、动态库或 POTCAR 库。
本机默认 VESTA_HOME 为 `~/.local/opt/VESTA`，VESTA_LIB_DIR 为 `~/.local/lib/vesta`，跨机器需显式设置。
ENV 解析通过 core/service_env.py；MATPLOTLIB_MCP_ENV/PYTHON 与 VESTA_MCP_ENV/PYTHON 可显式覆盖。
具备 cc、pkg-config 和 libpng 开发头文件时，安装脚本从本项目 native 源码编译通用 offscreen 库；缺少时明确报告 SKIP，不安装系统软件。本机已有外部 VESTA 部署可提供 ~/.local/opt/vesta-mcp/offscreen/vesta_offscreen.so，该外部运行组件不是原项目源码。ELF/差分的辅助库在 `~/.cache/vasp-research-agent` 按源码哈希编译。

## 客户端

MCP 注册模板在 `linux/mcp/config/servers.example.toml`。把占位绝对路径替换为本项目位置后再按客户端支持的格式合并。
本次不修改 OpenClaw、现有 MCP 客户端、全局命令或 SSH 配置。服务发现正常不等于模型调用或真实计算验收。
