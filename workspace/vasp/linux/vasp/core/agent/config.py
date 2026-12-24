"""Non-secret defaults plus user-private model settings; no Codex auth reuse."""
import json
import os
from pathlib import Path
import stat
from urllib.parse import urlsplit
from core.project import REPO_ROOT

PRIVATE_CONFIG=Path.home()/'.config/vasp-research-agent/agent.json'
DEFAULT_CONFIG=REPO_ROOT/'linux/vasp/config/agent.json'


def load(config_path=None):
    data=json.loads(DEFAULT_CONFIG.read_text())
    private=Path(config_path).expanduser() if config_path else PRIVATE_CONFIG
    if private.exists():
        extra=json.loads(private.read_text())
        if not isinstance(extra,dict) or set(extra)-set(data):raise ValueError('Agent 私有配置含未知字段')
        data.update(extra)
    for field,env in [('base_url','VASP_AGENT_BASE_URL'),('model','VASP_AGENT_MODEL')]:
        if os.environ.get(env):data[field]=os.environ[env]
    if data['protocol']!='chat_completions':raise ValueError('目前支持 OpenAI 兼容 chat_completions 协议')
    limits={'max_steps':(1,30),'max_tool_calls':(1,60),'max_completion_tokens':(512,32768),
            'model_timeout_seconds':(1,180),'tool_timeout_seconds':(1,600),
            'max_context_chars':(1000,1000000),'tool_context_chars':(1000,100000)}
    for name,(lo,hi) in limits.items():
        if type(data[name]) is not int or not lo<=data[name]<=hi:raise ValueError('配置范围不正确：'+name)
    if type(data['extraction_validated']) is not bool:raise ValueError('extraction_validated 必须为布尔值')
    return data


def credential(config):
    value=os.environ.get(config['api_key_env'],'').strip()
    if value:return value
    if config['api_key_file']:
        p=Path(config['api_key_file']).expanduser()
        if p.is_symlink() or not p.is_file():raise ValueError('API Key 文件缺失或为软链接')
        if stat.S_IMODE(p.stat().st_mode)&0o077:raise ValueError('API Key 文件权限必须为 0600 或更严格')
        return p.read_text().strip()
    return ''


def validate_model(config):
    url=urlsplit(config['base_url'])
    if url.scheme not in ('https','http') or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('请配置有效的模型 base_url，不在 URL 中放凭据')
    if url.scheme=='http' and url.hostname not in ('localhost','127.0.0.1','::1'):
        raise ValueError('远端模型接口须使用 HTTPS')
    if not config['model']:raise ValueError('请配置模型名称 VASP_AGENT_MODEL 或私有 agent.json')
    key=credential(config)
    if not key:raise ValueError('未配置 API Key；请设置指定环境变量或私有 Key 文件')
    return key
