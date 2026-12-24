"""Bounded agent-facing views; internal scientific/query data remains unchanged."""
from copy import deepcopy


def options(detail=False,limit=20,offset=0):
    if type(detail) is not bool:raise ValueError('detail 必须为布尔值')
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('limit 必须为 1–100')
    if type(offset) is not int or offset<0:raise ValueError('offset 必须为非负整数')


def _pick(value,keys):
    return {k:deepcopy(value[k]) for k in keys if k in value}


def _warnings(items):
    # Never discard a safety warning/code; bound text, rather than warning count.
    result=[]
    for item in items:
        if isinstance(item,dict):
            note=_pick(item,('code','message','path'))
            for k,v in list(note.items()):
                if isinstance(v,str) and len(v)>512:note[k]=v[:512]+'…';note['text_truncated']=True
            result.append(note)
        else:result.append(str(item)[:512])
    return result


def _run(item):
    result=_pick(item,('schema_version','queried_at','project','stage','component','run','paths',
                      'calculation','refresh_status','workflow','postprocess','upstream','workflow_runtime'))
    for section in ('workflow','calculation'):
        if isinstance(result.get(section,{}).get('error'),str):
            result[section]['error']=result[section]['error'][:512]
    result['warnings']=_warnings(item.get('warnings',[]))
    snapshot=item.get('remote_snapshot')
    if isinstance(snapshot,dict):
        result['remote_snapshot']=_pick(snapshot,('progress','fatal','checked_at'))
    if 'results' in item:
        files=item['results']
        result['result_summary']=dict(total=len(files),nonempty=sum(bool(f.get('nonempty')) for f in files),
                                    missing=sum(not f.get('nonempty') for f in files))
    return result


def present(kind,data,detail=False,limit=20,offset=0):
    """Copy only presentation fields. Collections are paged even in detail mode."""
    options(detail,limit,offset)
    result=deepcopy(data) if detail else (_run(data) if kind=='run' else
        _pick(data,('schema_version','queried_at','project','stage','component','run','status','source',
                    'freshness','verified','checked_at','user','running_count','queued_count','active_count',
                    'scope','error','refresh_status')))
    result['warnings']=_warnings(data.get('warnings',[])) if not detail else deepcopy(data.get('warnings',[]))
    fields={'projects':('projects',),'runs':('runs',),'results':('results','exports','available_actions'),
            'queue':('jobs',),'run':('results','exports','available_actions')}.get(kind)
    if fields is None:raise ValueError('未知查询视图')
    pages={}
    for field in fields:
        if kind=='run' and not detail and field=='results':continue
        values=data.get(field,[])
        selected=deepcopy(values[offset:offset+limit])
        if not detail:
            if field=='runs':selected=[_run(x) for x in selected]
            elif field=='results':selected=[_pick(x,('kind','path','nonempty','size_bytes','batch')) for x in selected]
            elif field=='jobs':selected=[_pick(x,('job_id','name','owner','state','category','queue','workdir')) for x in selected]
        result[field]=selected
        more=offset+len(selected)<len(values)
        pages[field]=dict(total=len(values),offset=offset,limit=limit,has_more=more,
                          next_offset=offset+len(selected) if more else None)
    result.update(view='detail' if detail else 'summary',pagination=pages)
    return result
