"""Private Agent task traces outside computation workspaces; no hidden reasoning."""
from datetime import datetime,timezone
import json
import os
import re
from pathlib import Path
import uuid
from core.project import WORKSPACES_ROOT


def state_root():
    base=Path(os.environ.get('XDG_STATE_HOME',str(Path.home()/'.local/state'))).expanduser()
    root=base/'vasp-research-agent/agent'
    if not root.is_absolute() or root.resolve()!=root or root.resolve().is_relative_to(WORKSPACES_ROOT.resolve()):
        raise ValueError('Agent 状态目录必须位于工作区之外，且不能含软链接')
    return root


class Journal:
    def __init__(self,root=None,secrets=()):
        base=Path(root) if root else state_root()
        if base.resolve()!=base or base.resolve().is_relative_to(WORKSPACES_ROOT.resolve()):raise ValueError('任务日志不能放计算工作区或软链接目录')
        self.id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:12]
        self.folder=base/'tasks'/self.id
        self.folder.mkdir(parents=True,mode=0o700,exist_ok=False)
        self.secrets=[x for x in secrets if x]

    def clean(self,value):
        if isinstance(value,dict):
            return {k:self.clean(v) for k,v in value.items() if k not in ('reasoning_content','thinking','api_key','authorization')}
        if isinstance(value,list):return [self.clean(x) for x in value]
        if isinstance(value,str):
            value=re.sub(r'<think>.*?</think>','[隐藏思考不记录]',value,flags=re.S)
            for secret in self.secrets:value=value.replace(secret,'[REDACTED]')
        return value

    def event(self,kind,data):
        path=self.folder/'events.jsonl'
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        with os.fdopen(fd,'a') as stream:
            stream.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),kind=kind,data=self.clean(data)),ensure_ascii=False)+'\n')

    def finish(self,result):
        fd=os.open(self.folder/'result.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as stream:json.dump(self.clean(result),stream,ensure_ascii=False,indent=2)
