"""Render VASPKIT DOS exports without smoothing or a second Fermi shift."""
from postprocess.plotters.figure_layout import save_figure
import json
import re
from pathlib import Path
import numpy as np
from core import run


def read_series(source):
    data = np.loadtxt(source, comments='#', ndmin=2)
    if data.shape[0] < 2 or data.shape[1] < 2 or not np.isfinite(data).all() or np.any(np.diff(data[:,0]) <= 0):
        raise ValueError('DOS 数据应为递增能量及有限密度列：'+source.name)
    header = next((line.lstrip('#').split() for line in source.read_text().splitlines() if line.lstrip().startswith('#') and 'energy' in line.lower()), [])
    if len(header) != data.shape[1]:
        raise ValueError('DOS 表头与数据列不匹配：'+source.name)
    down = bool(re.search(r'_(DW|DOWN)$', source.stem, re.I))
    curves = []
    for index, label in enumerate(header[1:], 1):
        values = data[:,index].copy()
        is_down = down or 'DOWN' in label.upper() or label.upper().endswith(('_DW', '-DW'))
        if is_down:
            values = -np.abs(values)
        curves.append((label, values))
    return data[:,0], curves


from postprocess.analysis.dos import sum_spd


def energy_suffix(bounds):
    """Use the actual displayed bounds, including intersection with available data."""
    values=[0. if float(value)==0 else float(value) for value in bounds]
    return '_'+format(values[0],'.12g')+'~'+format(values[1],'.12g')+'eV'


def export_path(stem, suffix='', data=False):
    """Keep a few readable views together instead of one flat file list."""
    if not stem.startswith('PDOS_'):return Path(stem+suffix+('.dat' if data else '.png'))
    spd='_SPD' in stem
    name=re.sub(r'_SPD(?=_|$)','',stem[5:])
    combined=name.endswith('_SPIN')
    if combined:name=name[:-5]
    spin=''
    for ending,label in (('_DOWN','down'),('_DW','down'),('_UP','up')):
        if name.endswith(ending):name=name[:-len(ending)];spin=label;break
    prefix='' if name=='SUM' else name+'-'
    if data:return Path('04-data')/(prefix+'spd'+('-'+spin if spin else '')+'.dat')
    if spin:return Path('03-spin-separated')/(prefix+spin+('-spd' if spd else '')+suffix+'.png')
    return Path('02-spd' if spd else '01-orbitals')/(prefix+('spd' if spd else 'orbitals')+suffix+'.png')


def render(folder, batch, target, logs, options):
    metadata = run.read_manifest(folder)
    export_record = run.log_dir(folder)/'vaspkit'/batch.name/'export.json'
    export = json.loads(export_record.read_text()) if export_record.is_file() else {}
    vaspkit_log = export_record.with_name('vaspkit.log')
    evidence = vaspkit_log.read_text(errors='replace') if vaspkit_log.is_file() else ''
    if export.get('energy_reference') != 'E-Ef' and 'Fermi Energy will be set to zero' not in evidence:
        raise ValueError('无法确认 DOS 能量已相对费米能级归零，请检查本批次提取记录')
    if export.get('source_run', folder.name) != folder.name:
        raise ValueError('DOS 导出来源 run 不匹配')
    files = sorted(p for p in batch.glob('*.dat') if p.name == 'TDOS.dat' or p.name.startswith('PDOS_'))
    if not files:
        raise ValueError('批次缺少 TDOS/PDOS 数据')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    policy=json.loads(Path(__file__).resolve().parents[2].joinpath("config/dos_plot.json").read_text())
    artifacts = []
    datasets=[]
    for source in files:
        if not source.resolve().is_relative_to(batch):raise ValueError('DOS 来源超出导出批次')
        energy,curves=read_series(source)
        datasets.append((source.stem,[source],energy,curves,False))
    for source in files:
        if not source.stem.upper().endswith('_UP'):continue
        partners=[p for p in files if p.stem in (source.stem[:-3]+'_DW',source.stem[:-3]+'_DOWN')]
        if not partners:continue
        if len(partners)!=1:raise ValueError('同一 PDOS 有多个下自旋文件，拒绝猜测配对')
        down=partners[0];energy,up_curves=read_series(source);down_energy,down_curves=read_series(down)
        if not np.array_equal(energy,down_energy):raise ValueError('上下自旋能量网格不一致，不能直接合图')
        if [x[0] for x in up_curves]!=[x[0] for x in down_curves]:raise ValueError('上下自旋轨道列不一致，不能直接合图')
        curves=[(label+' ↑',values) for label,values in up_curves]+[(label+' ↓',values) for label,values in down_curves]
        datasets.append((source.stem[:-3]+'_SPIN',[source,down],energy,curves,True))
    shell_mappings={}
    for stem,sources,energy,curves,combined in list(datasets):
        if not stem.startswith('PDOS_'):continue
        grouped=sum_spd(curves)
        if grouped is None:continue
        shells,mapping=grouped
        name=stem[:-5]+'_SPD_SPIN' if stem.endswith('_SPIN') else stem+'_SPD'
        datasets.append((name,sources,energy,shells,combined));shell_mappings[name]=mapping
    for stem,sources,energy,curves,combined in datasets:
        source=sources[0]
        if stem in shell_mappings:
            table=target/export_path(stem,data=True)
            table.parent.mkdir(parents=True,exist_ok=True)
            np.savetxt(table,np.column_stack([energy]+[values for _,values in curves]),
                       header='Energy_eV '+ ' '.join(label.replace(' ↑','_UP').replace(' ↓','_DW') for label,_ in curves))
            artifacts.append(dict(kind='data',path=str(table.relative_to(folder))))
        requested=options.get('energy_range',policy['default_energy_range_eV'])
        limits=[max(float(energy[0]),float(requested[0])),min(float(energy[-1]),float(requested[1]))]
        if limits[0]>=limits[1] or not np.any((energy>=limits[0])&(energy<=limits[1])):
            raise ValueError('能量范围与数据没有交集，请明确指定 energy_range')
        full=[float(energy[0]),float(energy[-1])]
        views=[('-full' if limits==full else energy_suffix(limits),limits)]
        if policy['full_range_companion'] and limits!=full:views.append(('-full',full))
        outputs=[]
        for suffix,bounds in views:
            image=target/export_path(stem,suffix)
            image.parent.mkdir(parents=True,exist_ok=True)
            fig,ax=plt.subplots(figsize=(8,5),layout='constrained')
            visible=(energy>=bounds[0])&(energy<=bounds[1])
            # Evaluate the two window boundaries on the original piecewise-linear curve.
            # Peaks wholly outside the window must not determine the displayed y limits.
            view_values=[np.concatenate((values[visible],np.interp(bounds,energy,values))) for _,values in curves]
            values_in_view=np.concatenate(view_values)
            low=min(0.,float(values_in_view.min()));high=max(0.,float(values_in_view.max()))
            mirrored=any(np.any(values<0) for values in view_values)
            if mirrored:low=-max(abs(low),abs(high));high=-low
            padding=max(high-low,1e-8)*policy['y_padding_fraction']
            try:
                for index,(label,values) in enumerate(curves):
                    if combined:
                        count=len(curves)//2
                        ax.plot(energy,values,color=f'C{index%count%10}',ls='-' if index<count else '--',
                                label=label[:-2] if index<count else '_nolegend_',lw=1.35)
                    else:ax.plot(energy,values,label=label,lw=1.35)
                ax.axvline(0,color='0.35',ls='--',lw=.9)
                ax.axhline(0,color='0.6',lw=.7)
                view_name='full range' if suffix=='-full' else 'near EF' if 'energy_range' not in options else 'selected range'
                ax.set(xlabel='E − Ef (eV)',ylabel='DOS (states/eV)',xlim=bounds,
                       ylim=(low-padding,high+padding),
                       title=f"{metadata.get('system_title') or metadata.get('project_id')} · {stem} · {view_name}")
                ax.tick_params(labelsize=10,direction='in',top=True,right=True)
                ax.xaxis.label.set_size(12);ax.yaxis.label.set_size(12)
                if combined:
                    ax.legend(title='↑ solid / ↓ dashed',fontsize=8,ncol=1,frameon=False,loc='upper left',bbox_to_anchor=(1.01,1.0))
                else:ax.legend(fontsize=9,ncol=min(3,len(curves)),frameon=False,loc='upper center',bbox_to_anchor=(.5,1.0))
                save_figure(fig,image)
            finally:plt.close(fig)
            outputs.append(dict(path=str(image.relative_to(folder)),energy_range=bounds,y_limits=[low-padding,high+padding]))
            artifacts.append(dict(kind='image',path=str(image.relative_to(folder))))
        report = dict(source=str(source.relative_to(folder)), source_sha256=run.sha256(source),
            source_run=folder.name, export_id=batch.name, energy_reference='E-Ef',
            sources=[dict(path=str(p.relative_to(folder)),sha256=run.sha256(p)) for p in sources],
            combined_spin=combined,combination='overlay; not a sum' if combined else None,
            orbital_sums=shell_mappings.get(stem),
            extra_energy_shift=0, smoothed=False, energy_range=limits,
            columns=[label for label, _ in curves], image=outputs[0]['path'],views=outputs,
            y_axis_policy='range of visible samples and interpolated window boundaries; symmetric for down-spin; no percentile clipping',
            spin_down_convention='negative absolute DOS for DW/DOWN')
        (logs/(stem+'.json')).write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    return artifacts
