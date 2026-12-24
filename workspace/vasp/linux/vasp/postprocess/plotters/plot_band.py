"""Plot VASPKIT reformatted bands without interpolation or extra energy shifts."""
from postprocess.plotters.figure_layout import save_figure
import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def plot(source, output, log, emin=-3.0, emax=3.0, project_name=None):
    source, output, log = map(Path, (source, output, log))
    if not np.isfinite([emin, emax]).all() or emin >= emax:
        raise ValueError('无效能量范围')
    metadata = {}
    for parent in source.parents:
        manifest = parent/'.run/run.json'
        if manifest.is_file():
            metadata = json.loads(manifest.read_text())
            break
    project_name = project_name or metadata.get('system_title') or metadata.get('project_id') or 'Band structure' 
    data=np.loadtxt(source)
    if data.ndim!=2 or data.shape[1]<2 or not np.isfinite(data).all():raise ValueError('能带数据格式无效')
    x,energies=data[:,0],data[:,1:]
    if np.any(np.diff(x)<0):raise ValueError('k 路径坐标不是递增顺序')
    labels=[];positions=[]
    for line in source.with_name('KLABELS').read_text().splitlines()[1:]:
        parts=line.split()
        if len(parts)==2:
            try:position=float(parts[1])
            except ValueError:continue
            labels.append(r'$\Gamma$' if parts[0].upper()=='GAMMA' else parts[0]);positions.append(position)
    if len(labels)<2:raise ValueError('缺少高对称点标签')
    # Use exact tabulated path coordinates; KLABELS rounds them to 3 decimals.
    nodes=[int(np.argmin(abs(x-position))) for position in positions]
    ticks=[float(x[node]) for node in nodes]
    name = source.stem.upper()
    spin = 'up' if name.endswith('_UP') else 'down' if name.endswith(('_DW', '_DOWN')) else 'non-spin-polarized'
    fig,ax=plt.subplots(figsize=(6.3,6.5),layout='constrained')
    for band in energies.T:ax.plot(x,band,color='#2457A7',lw=.8,alpha=.9)
    for tick in ticks[1:-1]:ax.axvline(tick,color='#bbbbbb',lw=.7,zorder=0)
    ax.axhline(0,color='#555555',ls='--',lw=.9,zorder=4)
    ax.set(xlim=(float(x[0]),float(x[-1])),ylim=(emin,emax),ylabel=r'$E-E_F$ (eV)',title=f'{project_name} · {spin}')
    ax.set_xticks(ticks,labels);ax.tick_params(direction='in',top=True,right=True,labelsize=11)
    ax.set_xlabel('Wave-vector path',fontsize=12);ax.yaxis.label.set_size(13)
    output.parent.mkdir(parents=True,exist_ok=True);log.parent.mkdir(parents=True,exist_ok=True)
    if output.exists() or log.exists():raise FileExistsError('图或记录已存在，不覆盖旧图')
    save_figure(fig,output);plt.close(fig)
    from core.run import sha256
    log.write_text(json.dumps({'source_sha256':sha256(source),'source':str(source.resolve()),'output':str(output.resolve()),'kpoints':len(x),'bands':energies.shape[1],
        'project_name':project_name,'source_run':metadata.get('run_id'),'export_batch':source.parent.name,
        'spin':spin,'energy_range_eV':[emin,emax],'energy_reference':'VASPKIT 211 already shifts Fermi energy to zero; no extra shift',
        'high_symmetry_positions':ticks,'high_symmetry_labels':['GAMMA' if label==r'$\Gamma$' else label for label in labels],
        'interpolated':False,'dpi':300},indent=2)+'\n')
    print(f'{output} ({len(x)} k-points, {energies.shape[1]} bands)')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('--output',type=Path,required=True);p.add_argument('--log',type=Path,required=True)
    p.add_argument('--emin',type=float,default=-3);p.add_argument('--emax',type=float,default=3);a=p.parse_args()
    plot(a.source,a.output,a.log,a.emin,a.emax)
