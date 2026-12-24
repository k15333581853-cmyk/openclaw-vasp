"""Read-only discovery of completed ELF sources and occupied destination IDs."""
from remote.python_exec import run_python


def scan(session, remote_root):
    script = f'''
from pathlib import Path
import re,json
root=Path({remote_root!r})
def entries(stage):
 return sorted([p.name for p in (root/stage).glob('run-*') if re.match(r'^run-\\d+$',p.name)],key=lambda n:int(n[4:]))
ready=[]
for rid in entries('04_chgdiff/combined'):
 p=root/'04_chgdiff/combined'/rid
 if p.is_symlink() or not p.is_dir():continue
 if not all((p/n).is_file() and (p/n).stat().st_size for n in ['ELFCAR','OUTCAR']):continue
 text=(p/'OUTCAR').read_text(errors='replace')
 if 'General timing and accounting' in text[-30000:] and 'aborting loop because EDIFF is reached' in text:ready.append(rid)
print('__ELF_INVENTORY__'+json.dumps({{'completed_source_runs':ready,'elf_runs':entries('07_elf')}}))
'''
    return run_python(session, script, '__ELF_INVENTORY__')
