# 目录框架

```text
vasp-research-agent/
├── README.md、AGENTS.md、VASP目录存放规则.txt
├── .venv/                         新建的命令行科学环境
├── linux/
│   ├── bin/                       本项目命令与链接，不安装全局命令
│   ├── server_sync.py、jumpserver_api.py
│   ├── server_config.example.json  占位连接模板，实际凭据在用户目录
│   ├── requirements.txt           已测环境精确版本快照
│   ├── install.sh、deploy-local.py
│   ├── mcp/
│   │   ├── query/、analysis/       查询及诊断分析入口
│   │   ├── matplotlib/            通用绘图、专业工具及独立 .venv
│   │   ├── vesta/                 服务、native 源码、独立 .venv 和本机编译产物
│   │   └── config/                不含凭据的客户端注册模板
│   ├── vasp/
│   │   ├── cli/、core/、stages/、remote/
│   │   ├── postprocess/           service、extractors、analysis、plotters、backends
│   │   ├── config/、templates/、tests/
│   │   └── README.md              简短入口
│   └── docs/
│       ├── project/               摘选清单、框架、校验
│       ├── vasp/                  使用、工作区、Agent、验收
│       ├── mcp/                   服务说明
│       └── server/                部署和私有配置
└── workspaces/                    初始为空，只存本项目计算数据
```

没有复制 windows、旧计算数据、旧虚拟环境、历史维护脚本、备份或旧审计材料。Skill 和计算提交 MCP 尚未新建，后续单独设计，不放空壳冒充已完成业务。

外部依赖：用户自己的 VASP/VASPKIT/LOBSTER/Bader/POTCAR 部署、PBS、JumpServer，以及本机 VESTA 软件与运行库。
已有本机 VESTA 默认位置为 `~/.local/opt/VESTA` 和 `~/.local/lib/vesta`；可用 VESTA_HOME、VESTA_LIB_DIR 显式配置。
项目运行代码不通过指向原项目的软链接引用旧源码。环境解释器自身保留系统 Python 的正常虚拟环境链接。

建模目录更新（2026-11-02）：新生成模型统一归项目根 models/<材料名>/run-NNN/{input,output,.run}，与 workspaces 并列。参考结构库保留原分组；具体路径、接口和迁移说明见 linux/docs/mcp/MODELING.md。历史说明中“新模型归通用结构库”的描述由此替代。

用户最新确认（2026-11-02，覆盖此前项目根 models 方案）：建模数据统一放 workspaces/00_models/<材料名>/run-NNN/{input,output,.run}，00_ 前缀便于在工作区目录列表中置顶；计算项目与 00_models 同级。00_models 不作为计算项目，不创建 project.json。工具/测试/通用说明仍在 linux，参考 CIF 分组和私有配置位置不变。
