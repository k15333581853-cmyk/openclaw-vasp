"""Runtime target and evidence checks independent of model instructions."""
import re
from core.agent.mcp_client import READ_ONLY,WRITES,EXTRACTION

STAGES={'01_opt':'opt','02_static':'static','03_bader':'bader','04_chgdiff':'chgdiff',
        '05_dos':'dos','06_band':'band','07_elf':'elf','08_cohp':'cohp'}


class PrerequisiteRequired(ValueError):
    """An unexecuted request can be corrected using a read-only query."""


class ClarificationRequired(ValueError):
    """A user choice is needed; continuing model tool calls cannot resolve it."""


def target(name,args):
    stage=args.get('stage')
    if not stage:
        stage='bader' if name=='vasp_analyze_bader' else next((x for x in ('dos','band','cohp','elf','chgdiff') if name.endswith('_'+x)),None)
    stage=STAGES.get(stage,stage)
    component=args.get('component')
    if name=='vasp_analysis_plot_cohp':component='03_cohp'
    if name=='vasp_analysis_plot_chgdiff':component='combined'
    return args.get('project_id'),stage,component,args.get('run_id')


class Policy:
    def __init__(self,scope=None):
        self.scope=scope or {};self.projects=[];self.runs=[];self.verified={};self.focus=None
        self.question='';self.checked_this_turn=set();self.export_focus={}

    def begin(self,question):
        self.question=question;self.checked_this_turn.clear()

    def observe(self,name,data,args):
        if name=='vasp_query_projects':self.projects=[x['project'] for x in data.get('projects',[])]
        if name=='vasp_query_runs':
            pid=args['project_id']
            # Multiple stage-filtered inventories must coexist for comparisons.
            keys={(x.get('project'),x.get('stage'),x.get('component'),x.get('run')) for x in self.runs}
            for x in data.get('runs',[]):
                x=dict(x);x.setdefault('project',pid)
                key=(x.get('project'),x.get('stage'),x.get('component'),x.get('run'))
                if key not in keys:self.runs.append(x);keys.add(key)
        if name=='vasp_query_run' and data.get('paths',{}).get('local'):
            key=target(name,args);self.verified[key]=data;self.focus=key;self.checked_this_turn.add(key)
        if name in {'vasp_analysis_plot_dos','vasp_analysis_plot_band'} and data.get('status')=='completed':
            self.export_focus[target(name,args)]=args['export_id']

    def check(self,name,args,allow_write,enable_extraction):
        if name not in READ_ONLY|WRITES|EXTRACTION:raise ValueError('工具不在 Agent 白名单中')
        if name in WRITES|EXTRACTION and not allow_write:
            raise ValueError('当前为只读会话；需启动时 --allow-write 才能生成分析或图片')
        if name in EXTRACTION and not enable_extraction:raise ValueError('提取入口尚未启用，不能执行新增提取')
        if not args.get('run_id'):return
        key=target(name,args);pid,stage,component,rid=key
        if not re.fullmatch(r'run-[0-9]{3,}',rid) or int(rid[4:])<1:raise ValueError('run 必须明确为 run-NNN')
        mentioned=[p for p in self.projects if re.search(r'(?<![A-Za-z0-9])'+re.escape(p)+r'(?![A-Za-z0-9])',self.question,re.I)]
        if mentioned and pid not in mentioned:raise ValueError('目标项目与本轮用户指定的项目不符')
        ids=re.findall(r'run-\d+',self.question)
        if ids and rid not in ids:raise ValueError('目标 run 与本轮用户指定的 run 不符')
        choices=[x for x in self.runs if x.get('project')==pid and x.get('stage')==stage and x.get('component')==component]
        scoped=(self.scope.get('project_id')==pid and self.scope.get('run_id')==rid
                and (not self.scope.get('stage') or STAGES.get(self.scope['stage'],self.scope['stage'])==stage)
                and self.scope.get('component')==component)
        explicit=rid in ids and (pid in mentioned or self.scope.get('project_id')==pid or self.focus and self.focus[0]==pid)
        unique=len(choices)==1 and choices[0].get('run')==rid and (pid in mentioned or self.scope.get('project_id')==pid or len(self.projects)==1 or self.focus and self.focus[0]==pid)
        previous=self.focus==key and not ids and (not mentioned or mentioned==[pid])
        if not (scoped or explicit or unique or previous):
            candidates='、'.join(x['run'] for x in choices)
            hint=(f'{pid} / {stage} 的候选为：{candidates}。请选择要操作的 run。' if candidates else '请明确这次要查询的项目、阶段与 run。')
            raise ClarificationRequired('目标尚不明确：'+hint+'如果你要查看服务器当前队列，可直接说“查队列”，无需选择 run。')
        if name in WRITES|EXTRACTION:
            evidence=self.verified.get(key)
            if not evidence or key not in self.checked_this_turn:raise PrerequisiteRequired('尚未执行写入。写入前必须在本轮先调用 vasp_query_run 核对同一项目、阶段和 run，再根据返回的 exports 继续原请求；无需用户重复要求。')
            if name in {'vasp_analysis_plot_dos','vasp_analysis_plot_band'}:
                exports=evidence.get('exports',[]);chosen=args.get('export_id')
                if chosen not in exports:raise ValueError('导出批次不在该 run 已查询的清单中')
                requested_tasks=re.findall(r'(?<![0-9])(111|113|114|115|211)(?![0-9])',self.question)
                mentioned_exports=[e for e in exports if e.lower() in self.question.lower()]
                candidates=mentioned_exports or [e for e in exports if any(e.startswith(t+'-') for t in requested_tasks)]
                # Match explicit element-orbital pairs without depending on order or case.
                pairs=re.findall(r'(?<![A-Za-z])([A-Z][a-z]?)\s*[-–—]\s*([spdf])(?=$|[^A-Za-z])',self.question,re.I)
                if pairs and not mentioned_exports:
                    pool=candidates or exports
                    candidates=[e for e in pool if all(re.search(r'(?<![A-Za-z])'+re.escape(el)+r'-'+orb+r'(?=$|[^A-Za-z])',e,re.I) for el,orb in pairs)]
                contextual=self.export_focus.get(key)==chosen and not requested_tasks and not mentioned_exports
                if not (len(exports)==1 or self.scope.get('export_id')==chosen or len(candidates)==1 and candidates[0]==chosen or contextual):
                    raise ClarificationRequired('导出批次有多个候选：'+'、'.join(candidates or exports)+'。请选择需要的批次；多个同类批次不能自动选择最新。')
