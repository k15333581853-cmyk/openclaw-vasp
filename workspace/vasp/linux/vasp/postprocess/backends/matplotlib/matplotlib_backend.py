"""Professional Matplotlib renderers shared by MCP and the workflow service."""
from pathlib import Path


def render_batch(folder, stage, batch, target, logs, options):
    if stage=='dos':
        from postprocess.plotters.plot_dos import render
        return render(folder,batch,target,logs,options)
    if stage!='band':raise ValueError('仅支持 DOS/Band 数据批次')
    from postprocess.plotters.plot_band import plot
    files=sorted(batch.glob('*REFORMATTED*BAND*.dat'))
    if not files:raise ValueError('导出批次缺少重排能带数据')
    artifacts=[]
    for source in files:
        if not source.resolve().is_relative_to(batch):raise ValueError('能带来源超出导出批次')
        image=target/(source.stem+'.png')
        plot(source,image,logs/(source.stem+'.json'),*options.get('energy_range',[-3,3]))
        artifacts.append(dict(kind='image',path=str(image.relative_to(folder))))
    return artifacts
