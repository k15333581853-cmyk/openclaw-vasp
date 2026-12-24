"""One live, read-only PBS queue snapshot for the connected account."""
import re
from core import run

CATEGORIES={'R':'running','B':'running','Q':'queued','W':'waiting','H':'held',
            'S':'suspended','T':'transiting','E':'exiting','C':'completed','F':'completed'}
LONG_HEAD=re.compile(r'^Job Id:\s*(\S+)\s*$',re.M)
SHORT_HEAD=re.compile(r'^\s*Job ID\s+Username\s+Queue\s+Jobname\b',re.M)
SHORT_ROW=re.compile(r'^\s*(\d+\S*)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+'
                     r'(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?\s*$')


def parse_short_jobs(text,user):
    """PBS 表格输出：Job ID/Username/Queue/Jobname/SessID/NDS/TSK/Memory/Time/S/Time。"""
    jobs=[];ids=set()
    for line in text.splitlines():
        if not SHORT_ROW.match(line):continue
        m=SHORT_ROW.match(line)
        jid,owner,queue,name=m.group(1),m.group(2),m.group(3),m.group(4)
        nodes,tasks,elapsed=m.group(6),m.group(7),m.group(11)
        state=m.group(10)
        if jid in ids:raise ValueError('PBS 返回重复任务编号')
        ids.add(jid)
        if owner!=user or state not in CATEGORIES:raise ValueError('PBS 任务归属或状态无法可靠核对')
        jobs.append(dict(job_id=jid,name=name,owner=owner,state=state,category=CATEGORIES[state],
                         queue=queue,workdir=None,
                         resources={k:v for k,v in (('Resource_List.nodes',nodes),
                                                   ('Resource_List.ncpus',tasks),
                                                   ('resources_used.walltime',elapsed)) if v}))
    if not jobs:raise ValueError('PBS 队列返回格式无法识别')
    return jobs


def parse_long_jobs(text,user):
    jobs=[];fields=None;key=None;ids=set()
    for line in text.splitlines():
        head=LONG_HEAD.match(line)
        if head:
            if head[1] in ids:raise ValueError('PBS 返回重复任务编号')
            ids.add(head[1]);fields={'job_id':head[1]};jobs.append(fields);key=None;continue
        if not line.strip():continue
        if fields is None:raise ValueError('PBS 队列返回格式无法识别')
        # PBS 把超长属性(如 Variable_List)用 TAB 缩进折行。折行行必须接回上一个属性:
        # 否则 TAB 缩进的 PBS_O_WORKDIR=… 会被当成新属性,Variable_List 被截断,
        # 队列查询就丢了任务所属目录(workdir 为 null),无法判断哪个项目的任务在跑。
        if line.startswith('\t'):
            if key:fields[key]+=line.strip()
            else:raise ValueError('PBS 队列属性格式无法识别')
            continue
        attr=re.match(r'^\s+([A-Za-z][A-Za-z0-9_.-]*)\s*=\s*(.*)$',line)
        if attr:key=attr[1];fields[key]=attr[2]
        elif line[:1].isspace() and key:fields[key]+=line.strip()
        else:raise ValueError('PBS 队列属性格式无法识别')
    return _long_result(jobs,user)


def _long_result(jobs,user):
    result=[]
    for f in jobs:
        owner=f.get('Job_Owner','').split('@',1)[0];state=f.get('job_state')
        if owner!=user or state not in CATEGORIES:raise ValueError('PBS 任务归属或状态无法可靠核对')
        match=re.search(r'(?:^|,)PBS_O_WORKDIR=([^,]+)',f.get('Variable_List',''))
        result.append(dict(job_id=f['job_id'],name=f.get('Job_Name'),owner=owner,state=state,
                           category=CATEGORIES[state],queue=f.get('queue'),
                           workdir=match[1] if match else None,
                           resources={k:f[k] for k in ('Resource_List.nodes','Resource_List.ncpus','Resource_List.walltime','resources_used.walltime') if k in f}))
    return result


def parse_jobs(text,user):
    if not text.strip():return []
    if SHORT_HEAD.search(text):return parse_short_jobs(text,user)
    if not LONG_HEAD.search(text):raise ValueError('PBS 队列返回格式无法识别')
    return parse_long_jobs(text,user)


def observe():
    result=dict(schema_version=1,status='unknown',source='remote_pbs_queue',freshness='unavailable',
                verified=False,checked_at=None,user=None,jobs=[],running_count=None,queued_count=None,
                active_count=None,warnings=[],error=None,
                scope='当前连接账号的 PBS 任务；不代表全服务器所有用户，也不包括未提交 PBS 的普通进程')
    try:
        from remote.workflow_jobs import remote_call
        script='''
import json,os,pwd,re,subprocess
user=pwd.getpwuid(os.getuid()).pw_name
def run(argv):
    return subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=20)
p=run(['qstat','-f','-u',user])
if len(p.stdout)>2097152:raise RuntimeError('PBS queue response exceeds 2 MiB')
# 这台服务器的 qstat 带 -u 时只给短表格,表格里没有工作目录列;
# 逐个任务再取一次长格式补齐 PBS_O_WORKDIR,否则队列里看不出任务属于哪个目录。
workdirs={}
if 'Job Id:' not in p.stdout:
    for jid in re.findall(r'(?m)^(\\S+)\\s+'+re.escape(user)+r'\\s',p.stdout)[:20]:
        q=run(['qstat','-f',jid])
        if q.returncode:continue
        text=re.sub(r'\\n\\t','',q.stdout)
        found=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',text)
        if found:workdirs[jid]=found.group(1)
print('__QUEUE__'+json.dumps(dict(user=user,returncode=p.returncode,stdout=p.stdout,stderr=p.stderr[:1000],workdirs=workdirs)))
'''
        data=remote_call(script,marker='__QUEUE__',timeout=90)
        if data['returncode']!=0:raise RuntimeError('qstat 查询失败：'+data.get('stderr',''))
        jobs=parse_jobs(data['stdout'],data['user'])
        workdirs=data.get('workdirs') or {}
        for job in jobs:
            if not job.get('workdir') and workdirs.get(job['job_id']):
                job['workdir']=workdirs[job['job_id']]
        result.update(status='completed',freshness='current',verified=True,user=data['user'],jobs=jobs,
                      running_count=sum(x['category']=='running' for x in jobs),
                      queued_count=sum(x['category'] in ('queued','waiting') for x in jobs),
                      active_count=sum(x['category']!='completed' for x in jobs))
        if data.get('stderr'):result['warnings'].append(data['stderr'])
    except Exception as exc:
        result['error']=dict(code='queue_unavailable',message=str(exc))
        result['warnings'].append('本次队列未可靠核实，不能据此回答没有运行任务。')
    result['checked_at']=run.now()
    return result
