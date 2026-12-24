"""Paths and independent run numbering for the two COHP components."""
from pathlib import Path, PurePosixPath
from core import run

COMPONENTS={'singlepoint':'01_singlepoint','second':'02_singlepoint','cohp':'03_cohp'}


def component_name(component):
    if component in COMPONENTS:return COMPONENTS[component]
    if component in COMPONENTS.values():return component
    raise ValueError('08_cohp 子阶段必须为 01_singlepoint、02_singlepoint 或 03_cohp')


def component_path(root,component):
    return Path(root)/'08_cohp'/component_name(component)


def list_runs(root,component):
    base=component_path(root,component)
    return sorted((p.name for p in base.glob('run-*') if p.is_dir() and run.RUN_RE.fullmatch(p.name)),key=lambda n:int(n[4:]))


def run_path(root,component,run_id):
    if not run.RUN_RE.fullmatch(run_id):raise ValueError('run 编号必须为 run-001 等格式')
    return component_path(root,component)/run_id


def remote_path(remote_root,component,run_id):
    if not run.RUN_RE.fullmatch(run_id):raise ValueError('run 编号无效')
    return str(PurePosixPath(remote_root)/'08_cohp'/component_name(component)/run_id)


def create_run(root,component,run_id=None):
    if run_id is None:
        existing=list_runs(root,component);run_id=f'run-{int(existing[-1][4:])+1:03d}' if existing else 'run-001'
    folder=run_path(root,component,run_id)
    folder.parent.mkdir(parents=True,exist_ok=True)
    folder.mkdir(exist_ok=False)
    for name in run.RUN_SUBDIRS:(folder/name).mkdir(parents=True)
    return run_id,folder


def parse_nbands(text):
    import re
    # Prefer the actual dimensions header over any requested/adjusted parameter echo.
    preferred=re.findall(r'number of bands\s+NBANDS\s*=\s*(\d+)',text,re.I)
    values={int(x) for x in (preferred or re.findall(r'\bNBANDS\s*=\s*(\d+)',text))}
    if len(values)!=1 or min(values)<1:raise ValueError('OUTCAR 中没有唯一、有效的实际 NBANDS')
    return values.pop()


def validate_pairs(pairs,natoms):
    import re
    if isinstance(pairs,str):
        import unicodedata
        # Normalize full-width digits/punctuation and common pasted dash variants.
        pairs=unicodedata.normalize('NFKC',pairs).translate(str.maketrans({
            '，':',','、':',','；':';','：':':',
            **{dash:'-' for dash in '‐‑‒–—−﹘'},
        }))
        pairs=re.sub(r'(?<=\d)\s*([-:])\s*(?=\d)',r'\1',pairs)
        result=[]
        for token in re.split(r'[,;\s]+',pairs.strip()):
            if not token:continue
            match=re.fullmatch(r'(\d+)[-:](\d+)',token)
            if not match:raise ValueError('原子对格式：73-1,73-2；编号从 1 开始')
            result.append(tuple(map(int,match.groups())))
        pairs=result
    result=[];seen=set()
    for pair in pairs:
        if len(pair)!=2 or any(isinstance(n,bool) or not isinstance(n,int) for n in pair):raise ValueError('原子编号必须为整数')
        a,b=pair
        if a==b or not 1<=a<=natoms or not 1<=b<=natoms:raise ValueError(f'原子编号必须在 1–{natoms} 内，且为两个不同原子')
        key=tuple(sorted(pair))
        if key not in seen:result.append([a,b]);seen.add(key)
    if not result:raise ValueError('至少选择一组原子对')
    return result


def lobsterin_text(pairs,emin=-5,emax=5):
    import math
    if not all(math.isfinite(x) for x in (emin,emax)) or emin>=emax:raise ValueError('能量范围无效，应为起点小于终点')
    return '\n'.join([f'COHPstartEnergy {emin:g}',f'COHPendEnergy {emax:g}',
        *[f'cohpbetween atom {a} and atom {b}' for a,b in pairs]])+'\n'
