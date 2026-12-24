"""Create checkout-local VASP command links; never change global commands."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
BIN=ROOT/'linux/bin'
NAMES='s_vasp_go s_vasp_prep s_vasp_static s_vasp_dos s_vasp_band s_vasp_cohp s_vasp_elf s_vasp_chgdiff s_vasp_bader s_vasp_new s_vasp_status s_vasp_tail s_vasp_watch s_vasp_query s_vasp_potcar s_cif2poscar'.split()
def main():
    action=sys.argv[1] if len(sys.argv)>1 else 'install'
    if action not in ('install','uninstall'):raise SystemExit('用法: deploy-local.py [install|uninstall]')
    targets=[BIN/name for name in NAMES]
    for p in targets:
        if p.is_symlink() and p.readlink()==Path('school-tools'):continue
        if p.exists() or p.is_symlink():raise SystemExit('本地命令冲突，未改动：'+str(p))
    for p in targets:
        if action=='install' and not p.is_symlink():p.symlink_to('school-tools')
        elif action=='uninstall' and p.is_symlink() and p.readlink()==Path('school-tools'):p.unlink()
    print('新项目本地命令目录：'+str(BIN)+'；原项目全局命令保持不变。')
if __name__=='__main__':main()
