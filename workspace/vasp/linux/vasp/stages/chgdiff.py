"""Charge-density difference (CDD) stage.

Prepares the three component runs (combined / substrate / adsorbate) from
a finished optimization run, renders their INCAR/KPOINTS/PBS, extracts
the matching POTCAR segments, and writes run.json manifests.
"""

import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from core import project as project_module
from core import structure as structure_module
from core import potcar as potcar_module
from core import incar as incar_module


CHGDIFF_COMPONENTS = ("combined", "substrate", "adsorbate")
REQUIRED_INPUT_NAMES = ("POSCAR", "POTCAR", "INCAR", "KPOINTS", "runvasp.pbs")
NGXF_OUTCAR_RE = re.compile(
    r"NGXF\s*=\s*(\d+)\s+NGYF\s*=\s*(\d+)\s+NGZF\s*=\s*(\d+)", re.IGNORECASE
)


def _tools_root() -> Path:
    return TOOLS_ROOT


def _template(name: str) -> Path:
    return _tools_root() / "templates" / "chgdiff" / name


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_ngxf_from_outcar(path: Path) -> tuple[int, int, int]:
    if not path.exists():
        raise FileNotFoundError(f"OUTCAR 不存在: {path}")
    text = path.read_text()
    match = NGXF_OUTCAR_RE.search(text)
    if not match:
        raise ValueError(f"{path} 中找不到 NGXF/NGYF/NGZF")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _copy_template(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _format_kpoints(kpoints: dict) -> str:
    grid = kpoints["grid"]
    ktype = kpoints.get("type", "Gamma")
    header = kpoints.get("header", "K-Spacing Value to Generate K-Mesh: 0.040")
    return "\n".join([
        header,
        "0",
        ktype,
        "  " + "    ".join(str(n) for n in grid),
        "0.0  0.0  0.0",
        "",
    ])


def _read_common_pbs() -> str:
    pbs = _tools_root() / "templates" / "common" / "runvasp.pbs"
    if not pbs.exists():
        raise FileNotFoundError(f"PBS 模板缺失: {pbs}")
    return pbs.read_text()


def _render_pbs(common_text: str, project: dict, pbs_name: str) -> str:
    """Replace the placeholder -N with the actual PBS name."""
    return re.sub(r"#PBS\s+-N\s+\S+", f"#PBS -N {pbs_name}", common_text, count=1)


def _incar_substitutions(project: dict) -> dict:
    return {
        "system_title": project["system_title"],
        "encut": project["encut"],
        "shared_ngxf": project["shared_ngxf"],
        "shared_ngyf": project["shared_ngyf"],
        "shared_ngzf": project["shared_ngzf"],
        "vdw_IVDW": project["vdw_settings"]["IVDW"],
        "pbs_n_nodes": project["pbs_resources"]["nodes"],
        "pbs_n_ppn": project["pbs_resources"]["ppn"],
        "pbs_ncore": project["pbs_resources"]["ncore"],
        "pbs_kpar": project["pbs_resources"]["kpar"],
    }


def _species_for_component(project: dict, component: str) -> list[str]:
    if component == "combined":
        return list(project["elements"])
    if component == "substrate":
        return project_module.substrate_elements(project)
    if component == "adsorbate":
        return project_module.adsorbate_elements(project)
    raise ValueError(f"未知 chgdiff 分量: {component}")


def prepare(project_id: str, run_id: str = "run-001",
            workspaces_root: Path | None = None, standard: bool = True, opt_run: str | None = None) -> dict:
    """Prepare combined/substrate/adsorbate input directories.

    Returns a summary dict keyed by component, listing the produced paths
    and any anomalies. Exits non-zero if validation fails.
    """
    if opt_run is not None:
        from core.run import RUN_RE
        if not RUN_RE.fullmatch(opt_run):raise ValueError('来源 run 编号无效')
    project = project_module.load(project_id, workspaces_root)
    project_module.validate(project)

    if opt_run:
        from core import run as run_module
        base=run_module.run_path(project_module.local_project_root(project_id,workspaces_root),'opt',opt_run)
        opt_input, opt_output = base/'input', base/'output'
    else:
        opt_input = project_module.local_opt_input_dir(project_id, workspaces_root)
        opt_output = project_module.local_opt_output_dir(project_id, workspaces_root)
    contcar = opt_output / "CONTCAR"
    outcar = opt_output / "OUTCAR"
    opt_potcar = opt_input / "POTCAR"

    for f in (contcar, outcar, opt_potcar):
        if not f.exists():
            sys.exit(f"缺少 {f};先完成 01_opt 归档")

    actual_ngxf, actual_ngyf, actual_ngzf = _read_ngxf_from_outcar(outcar)
    declared = (
        project["shared_ngxf"],
        project["shared_ngyf"],
        project["shared_ngzf"],
    )
    if (actual_ngxf, actual_ngyf, actual_ngzf) != declared:
        print("[注意] OUTCAR NGXF/NGYF/NGZF 与 project.json 不一致,使用 OUTCAR 实际值")
        project["shared_ngxf"] = actual_ngxf
        project["shared_ngyf"] = actual_ngyf
        project["shared_ngzf"] = actual_ngzf

    poscar_data = structure_module.load(contcar)
    species_in_poscar = poscar_data.element_counts()
    if species_in_poscar != project["element_counts"]:
        sys.exit(
            f"CONTCAR 元素分布 {species_in_poscar} 与 project.json "
            f"{project['element_counts']} 不一致"
        )

    summary: dict = {"components": {}, "ngxf_ngyf_ngzf": declared}

    combined_run_dir = project_module.local_chgdiff_run_dir(
        project_id, "combined", run_id, workspaces_root
    )

    if standard:
        from core import run as run_module
        for component in CHGDIFF_COMPONENTS:
            folder=project_module.local_chgdiff_run_dir(project_id,component,run_id,workspaces_root)
            folder.mkdir(parents=True,exist_ok=False)
            for sub in run_module.RUN_SUBDIRS:(folder/sub).mkdir(parents=True,exist_ok=True)
    derived_by_component: dict = {}
    input_files_by_component: dict = {}

    for component in CHGDIFF_COMPONENTS:
        target_species = _species_for_component(project, component)
        if component == "combined":
            derived = structure_module.derive_combined(poscar_data)
        else:
            derived = structure_module.derive_subset(poscar_data, target_species)
        derived_by_component[component] = derived

        if component == "combined":
            target_dir = combined_run_dir / 'input' if standard else combined_run_dir
        else:
            target_dir = (project_module.local_chgdiff_run_dir(project_id,component,run_id,workspaces_root)/'input'
                          if standard else combined_run_dir / component)

        target_dir.mkdir(parents=True, exist_ok=True)

        poscar_dst = target_dir / "POSCAR"
        structure_module.write(poscar_dst, derived)

        # POTCAR 段顺序必须跟随实际写入的 POSCAR 元素顺序,而不是 project.json
        # 的声明顺序。VASP 按 POSCAR 物种顺序依次分配 POTCAR 段,两者不一致时
        # 原子会拿到别的元素的赝势(例如 Cu 原子拿到 C 势),计算不会报错但结果无效。
        potcar_species = list(derived.elements)
        potcar_text = potcar_module.extract_segments(opt_potcar, potcar_species)
        potcar_dst = target_dir / "POTCAR"
        potcar_module.write_potcar(potcar_dst, potcar_text)
        if not potcar_module.verify_species_order(potcar_dst, potcar_species):
            sys.exit(f"{potcar_dst} 元素顺序与 {poscar_dst} 的 {potcar_species} 不一致")

        substitutions = _incar_substitutions(project)
        incar_dst = target_dir / "INCAR"
        incar_text = incar_module.render_file(
            _template("INCAR"), substitutions
        )
        incar_dst.write_text(incar_text)

        # 复制 vdw_kernel.bindat(避免 VASP 自己算 kernel 卡住)
        vdw_kernel_src = _template("vdw_kernel.bindat")
        if vdw_kernel_src.exists():
            shutil.copy2(vdw_kernel_src, target_dir / "vdw_kernel.bindat")

        kpoints_dst = target_dir / "KPOINTS"
        kpoints_dst.write_text(_format_kpoints(project["kpoints"]))

        pbs_name = project_module.pbs_name(project, component)
        pbs_text = _render_pbs(_read_common_pbs(), project, pbs_name)
        pbs_dst = target_dir / "runvasp.pbs"
        pbs_dst.write_text(pbs_text)
        pbs_dst.chmod(0o755)

        input_files_by_component[component] = {
            "POSCAR": {
                "path": f"{component}/POSCAR" if component != "combined" else "POSCAR",
                "sha256": _sha256(poscar_dst),
                "source": str(contcar),
            },
            "POTCAR": {
                "path": f"{component}/POTCAR" if component != "combined" else "POTCAR",
                "sha256": _sha256(potcar_dst),
                "source": str(opt_potcar),
                "species_order": list(derived.elements),
            },
            "INCAR": {
                "path": f"{component}/INCAR" if component != "combined" else "INCAR",
                "sha256": _sha256(incar_dst),
                "template": "templates/chgdiff/INCAR",
            },
            "KPOINTS": {
                "path": f"{component}/KPOINTS" if component != "combined" else "KPOINTS",
                "sha256": _sha256(kpoints_dst),
            },
            "runvasp.pbs": {
                "path": f"{component}/runvasp.pbs" if component != "combined" else "runvasp.pbs",
                "sha256": _sha256(pbs_dst),
                "template": "templates/common/runvasp.pbs",
                "rendered_name": pbs_name,
            },
        }

    run_json = {
        "schema_version": 3,
        "project_id": project_id,
        "stage": "chgdiff",
        "component": "combined",
        "run_id": run_id,
        "status": "prepared",
        "dependencies": [f"01_opt/{opt_output.parent.name}"],
        "job_ids": {},
        "remote_directory": None,
        "remote_base": project["remote_base"],
        "system_title": project["system_title"],
        "elements": project["elements"],
        "element_counts": project["element_counts"],
        "substrate_elements": project["substrate_elements"],
        "adsorbate_elements": project["adsorbate_elements"],
        "kpoints": project["kpoints"],
        "encut": project["encut"],
        "vdw_settings": project["vdw_settings"],
        "ngxf": project["shared_ngxf"],
        "ngyf": project["shared_ngyf"],
        "ngzf": project["shared_ngzf"],
        "layout": {
            "combined_root": str(combined_run_dir),
            "components": {
                component: str(combined_run_dir if component == "combined"
                                else combined_run_dir / component)
                for component in CHGDIFF_COMPONENTS
            },
        },
        "components": {
            component: {
                "pbs_name": project_module.pbs_name(project, component),
                "species": _species_for_component(project, component),
                "input_files": input_files_by_component[component],
            }
            for component in CHGDIFF_COMPONENTS
        },
        "timestamps": {
            "prepared_at": _now(),
        },
    }
    (combined_run_dir / ".run/logs").mkdir(parents=True,exist_ok=True)
    (combined_run_dir / ".run/run.json").write_text(json.dumps(run_json, indent=2))

    for component in CHGDIFF_COMPONENTS:
        target_species = _species_for_component(project, component)
        if component == "combined":
            target_dir = combined_run_dir
            remote_path = project_module.remote_run_path(project, "combined", run_id)
        else:
            target_dir = combined_run_dir / component
            remote_path = (
                f"{project_module.remote_run_path(project, 'combined', run_id)}"
            )
        summary["components"][component] = {
            "run_dir": str(combined_run_dir),
            "target_dir": str(target_dir),
            "poscar_sha256": input_files_by_component[component]["POSCAR"]["sha256"],
            "potcar_sha256": input_files_by_component[component]["POTCAR"]["sha256"],
            "potcar_species": target_species,
            "pbs_name": project_module.pbs_name(project, component),
            "remote_path": remote_path,
            "remote_target_dir": (
                f"{remote_path}/{'' if component == 'combined' else component}"
            ),
        }

    if standard:
        from core import run as run_module
        run_json['layout']={'components':{}}
        for component in CHGDIFF_COMPONENTS:
            run_json['components'][component].update(run_id=run_id,remote_directory=project_module.remote_run_path(project,component,run_id))
        for component in CHGDIFF_COMPONENTS:
            folder=project_module.local_chgdiff_run_dir(project_id,component,run_id,workspaces_root)
            remote=project_module.remote_run_path(project,component,run_id)
            info=run_json['components'][component]
            info.update(run_id=run_id,remote_directory=remote)
            run_json['layout']['components'][component]=str(folder)
            m=dict(project_id=project_id,stage='chgdiff',component=component,run_id=run_id,
                status='prepared',remote_planned=remote,job_id=None,
                dependencies=run_json['dependencies'],input_files=info['input_files'])
            m.update(ngxf=actual_ngxf,ngyf=actual_ngyf,ngzf=actual_ngzf,
                     fft_grid_source={'path':str(outcar),'sha256':run_module.sha256(outcar)})
            for name,value in m['input_files'].items():value['path']='input/'+name
            if component=='combined':
                m.update(components=run_json['components'],layout=run_json['layout'])
            run_module.write_manifest(folder,m)
            summary['components'][component].update(target_dir=str(folder/'input'),run_dir=str(folder),remote_target_dir=remote)
        summary['run_id']=run_id
    return summary


def status_summary(project_id: str, run_id: str = "run-001",
                   workspaces_root: Path | None = None) -> None:
    project = project_module.load(project_id, workspaces_root)
    for component in CHGDIFF_COMPONENTS:
        run_dir = project_module.local_chgdiff_run_dir(
            project_id, component, run_id, workspaces_root
        )
        run_json = run_dir / ".run/run.json"
        if not run_json.exists():
            print(f"[{component}] 尚未 prepare: {run_dir}")
            continue
        data = json.loads(run_json.read_text())
        print(
            f"[{component}] status={data.get('status')} "
            f"job_id={data.get('job_id')} pbs={data.get('remote_name')}"
        )


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.exit("用法: stages/chgdiff.py <project_id> [run_id] [--workspaces-root PATH]")
    project_id = argv[1]
    run_id = argv[2] if len(argv) > 2 and not argv[2].startswith("--") else "run-001"
    workspaces_root = None
    for i, arg in enumerate(argv):
        if arg == "--workspaces-root" and i + 1 < len(argv):
            workspaces_root = Path(argv[i + 1]).expanduser()
    summary = prepare(project_id, run_id=run_id, workspaces_root=workspaces_root)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
