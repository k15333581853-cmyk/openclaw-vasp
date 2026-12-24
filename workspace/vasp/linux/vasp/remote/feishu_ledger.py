"""Private run ledger; updates only explicitly selected/monitored runs."""
import hashlib
import json
from pathlib import Path
import re
import uuid

from core import run, workflow
from remote.feishu_delivery import Client, CONFIG

FIELDS = ['任务标识','记录类型','项目','阶段','分支','Run','状态','核实时间','上游来源','说明']


def setup():
    """Persist app identity immediately; never recreate after partial setup."""
    config=json.loads(CONFIG.read_text())
    client=Client()
    if not config.get('ledger'):
        config['ledger']={'status':'creating'}
        workflow.atomic_json(CONFIG,config)
        response=client.request('POST','bitable/v1/apps',{'name':'VASP 计算任务台账','folder_token':''})
        app=response['data']['app']
        config['ledger']={'status':'app_created','app_token':app['app_token'],'url':app['url']}
        workflow.atomic_json(CONFIG,config)
    ledger=config['ledger']
    if not ledger.get('app_token'):
        raise ValueError('创建台账回执未知，先在飞书核对，禁止自动重复创建')
    token=ledger['app_token']
    if not ledger.get('table_id'):
        tables=client.request('GET',f'bitable/v1/apps/{token}/tables?page_size=100')['data'].get('items',[])
        matching=[t for t in tables if t['name']=='计算任务']
        if matching:
            ledger['table_id']=matching[0]['table_id']
        else:
            response=client.request('POST',f'bitable/v1/apps/{token}/tables',
                                    {'table':{'name':'计算任务','default_view_name':'全部任务',
                                              'fields':[{'field_name':name,'type':1} for name in FIELDS]}})
            ledger['table_id']=response['data']['table_id']
        workflow.atomic_json(CONFIG,config)
    # Grant only this already paired human; never make public or organization-wide.
    if not ledger.get('owner_access'):
        response=client.request('POST',f'drive/v1/permissions/{token}/members?type=bitable&need_notification=false',
                                {'member_type':'openid','member_id':config['recipient'],'perm':'full_access'})
        ledger['owner_access']=True
        workflow.atomic_json(CONFIG,config)
    ledger['status']='ready'
    workflow.atomic_json(CONFIG,config)
    CONFIG.chmod(0o600)
    return dict(status='ready',url=ledger['url'],table_id=ledger['table_id'],owner_access=True)


def row_key(target):
    value={k:target.get(k) for k in ('project_id','stage','component','run_id')}
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()[:24]


def upsert(fields):
    config=json.loads(CONFIG.read_text());ledger=config.get('ledger',{})
    if ledger.get('status')!='ready':raise ValueError('多维表格台账未完成配置')
    key=fields['任务标识']
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',key):raise ValueError('任务标识无效')
    token,table=ledger['app_token'],ledger['table_id']
    client=Client();base=f'bitable/v1/apps/{token}/tables/{table}/records'
    # Search server-side before creating; recover receipts instead of duplicating rows.
    result=client.request('POST',base+'/search',{'filter':{'conjunction':'and','conditions':[
        {'field_name':'任务标识','operator':'is','value':[key]}]},'page_size':100})
    records=result['data'].get('items',[])
    if len(records)>1:raise ValueError('台账任务标识重复，拒绝自动选择或删除')
    if records:
        return client.request('PUT',base+'/'+records[0]['record_id'],{'fields':fields})
    # Stable client_token makes network retries for the same logical row idempotent.
    digest=hashlib.sha256((ledger['app_token']+'/'+table+'/'+key).encode()).digest()
    token=str(uuid.UUID(bytes=digest[:16],version=4))
    return client.request('POST',base+'?client_token='+token,{'fields':fields})


def sync(target, result=None):
    from remote.card_monitor import folder_for
    folder=folder_for(target['project_id'],target['run_id'],target['stage'],target.get('component'))
    if folder.resolve()!=folder:raise ValueError('run 不能通过软链接重定向')
    metadata=run.read_manifest(folder)
    source={k:v for k,v in metadata.items() if k.startswith('source_') or k=='dependencies'}
    status=(result or {}).get('calculation_status',metadata.get('status','unknown'))
    if (result or {}).get('calculation_complete'):status='workflow_completed'
    fields={'任务标识':row_key(target),'记录类型':'计算任务','项目':target['project_id'],'阶段':target['stage'],
            '分支':target.get('component') or '', 'Run':target['run_id'],'状态':status,
            '核实时间':(result or {}).get('checked_at') or '', '上游来源':json.dumps(source,ensure_ascii=False),
            '说明':'实时监控快照；时间为空时未取得可靠远端核实时间。' if result else '本地历史记录，未查询实时 PBS。'}
    with workflow.lock(folder,'feishu-ledger'):
        receipt=upsert(fields)
    return dict(status='synced',record_id=receipt['data']['record']['record_id'])
