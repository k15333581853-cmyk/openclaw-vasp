"""COHP curves and annotated bond reports."""
import json,re
from core import project,run,cohp
from postprocess.analysis.cohp import parse_icohplist
from postprocess.plotters.figure_layout import save_figure

def _render_results_native(project_id,run_id):
    """Read ICOHPLIST values and annotate the corresponding COHPCAR curves locally."""
    folder=cohp.run_path(project.local_project_root(project_id),'cohp',run_id)
    m=run.read_manifest(folder)
    out=run.output_dir(folder);records=parse_icohplist((out/'ICOHPLIST.lobster').read_text())
    wanted={tuple(sorted(x)) for x in m['atom_pairs']};records=[x for x in records if tuple(sorted(x['atoms'])) in wanted]
    if {tuple(sorted(x['atoms'])) for x in records}!=wanted:raise ValueError('ICOHPLIST 未包含全部选定键')
    log=(run.log_dir(folder)/'lobsterout').read_text()
    summary={'bonds':records,'energy_range_ev':m['energy_range'],
             'spilling_lines':[x.strip() for x in log.splitlines() if 'spilling' in x.lower()],
             'interpretation':'ICOHP is a bonding descriptor, not a bond dissociation energy; compare within this same structure and method.'}
    index=1
    while True:
        suffix='' if index==1 else '-'+str(index)
        image=out/('COHP'+suffix+'.png');json_report=out/('bond-strength'+suffix+'.json');text_report=out/('bond-strength'+suffix+'.txt')
        plot_record=run.log_dir(folder)/('plot'+suffix+'.json')
        if not any(p.exists() for p in (image,json_report,text_report,plot_record)):break
        index+=1
    summary['files']=[str(p.relative_to(folder)) for p in (image,json_report,text_report,plot_record)]+['.run/run.json']
    json_report.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    text=(out/'COHPCAR.lobster').read_text();rows=[];labels=[]
    for line in text.splitlines():
        if re.match(r'No\.\d+:',line.strip()):labels.append(line.strip())
        try:row=[float(x) for x in line.split()]
        except ValueError:continue
        if len(row)>=7:rows.append(row)
    array=np.asarray(rows)
    if not len(array):raise ValueError('COHPCAR 没有数值曲线')
    # Columns: energy, average COHP/ICOHP, then one COHP/ICOHP pair per bond.
    count=len(m['atom_pairs']);stride=2*(count+1);spins=(array.shape[1]-1)//stride
    if spins not in (1,2):raise ValueError('COHPCAR 列数与选定键数不一致')
    parsed=[]
    for label in labels:
        match=re.fullmatch(r'No\.(\d+):([A-Za-z]+)(\d+)->([A-Za-z]+)(\d+)\(([^)]+)\)',label)
        if not match:raise ValueError('COHPCAR 键标签无法识别：'+label)
        parsed.append((int(match[3]),int(match[5])))
    if len(parsed)!=count:raise ValueError('COHPCAR 键标签数量与选择不一致')
    fig,ax=plt.subplots(figsize=(6.3,6.4))
    for pair in m['atom_pairs']:
        key=tuple(sorted(pair))
        indices=[i for i,x in enumerate(parsed) if tuple(sorted(x))==key]
        matches=[x for x in records if tuple(sorted(x['atoms']))==key]
        if len(indices)!=1 or len(matches)!=1:raise ValueError('无法唯一匹配曲线与 ICOHP 原子对')
        i=indices[0];bond=matches[0]
        values=sum(array[:,3+2*i+s*stride] for s in range(spins))
        label='–'.join(e+str(n) for e,n in zip(bond['elements'],bond['atoms']))
        ax.plot(-values,array[:,0],label=f"{label}    ICOHP = {bond['icohp_ev']:.5f} eV",lw=1.7,ls='-' if i==0 else '--')

    ax.axhline(0,color='0.4',lw=.7,ls='--');ax.axvline(0,color='0.65',lw=.7)
    ax.set(xlabel='−COHP (eV)',ylabel=r'$E-E_F$ (eV)',ylim=m['energy_range'])
    ax.legend(frameon=False,loc='upper center',bbox_to_anchor=(.5,-.14),fontsize=10)
    fig.tight_layout();save_figure(fig,image);plt.close(fig)
    report=['COHP bond analysis','ICOHP source: ICOHPLIST.lobster (at EF)',
            'Curve source: COHPCAR.lobster; plotted as -COHP versus E-EF','']
    for bond in sorted(records,key=lambda x:x['icohp_ev']):
        label='–'.join(e+str(n) for e,n in zip(bond['elements'],bond['atoms']))
        report.append(f"{label}: ICOHP = {bond['icohp_ev']:.5f} eV; length = {bond['length_angstrom']:.5f} Angstrom")
    report.append('More negative bonding ICOHP suggests stronger bonding within the same calculation; ICOHP is not a dissociation energy.')
    report.append('Projection-quality warnings and the source geometry convergence must be considered before interpreting small differences.')
    text_report.write_text('\n'.join(report)+'\n')
    plot_record.write_text(json.dumps({'curve_source':'output/COHPCAR.lobster',
        'annotation_source':'output/ICOHPLIST.lobster','annotated_icohp_ev':{x['label']:x['icohp_ev'] for x in records},
        'image':str(image.relative_to(folder)),'updated_at':run.now()},indent=2)+'\n')
    run.update_manifest(folder,status='completed',timestamps={'completed_at':run.now()},bond_strength=records)
    return summary


def render_results(project_id,run_id):
    """Public automatic/CLI entry: always use the registered Matplotlib MCP."""
    from postprocess.backends.matplotlib.matplotlib_mcp import render_cohp
    return render_cohp(project_id,run_id)
