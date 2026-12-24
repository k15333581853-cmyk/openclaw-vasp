"""chgdiff 的 POTCAR 段顺序必须与实际 POSCAR 元素顺序逐位一致。

VASP 按 POSCAR 中的物种顺序依次分配 POTCAR 数据段，不按 TITEL 名字匹配。
当 POSCAR 元素顺序与 POTCAR 段顺序不一致时，原子会拿到别的元素的赝势，
计算不会报错但电子数与体系都错了（Cu-demo 曾因此得到 +949 eV 的总能）。
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import potcar, run, structure


def _segment(element: str, header: bool = False) -> str:
    """一个自包含的 POTCAR 段；header=True 时带上 VASP 需要的文件头。"""
    head = ""
    if header:
        head = f"  PAW_PBE {element} 01Jan2000\n   1.0000000000000\n"
    return (
        head
        + f"   TITEL  = PAW_PBE {element} 01Jan2000\n"
        + "   LULTRA =        F\n"
        + f"   POMASS =   1.000; ZVAL   =   1.000\n"
        + "End of Dataset\n"
    )


def _write_potcar(path: Path, species: list[str]) -> None:
    """按给定顺序写一个多段 POTCAR；第一段带文件头。"""
    path.write_text("".join(
        _segment(e, header=(i == 0)) for i, e in enumerate(species)
    ))


def _write_poscar(path: Path, elements: list[str], counts: list[int]) -> None:
    lines = ["fixture", "1.0"]
    lines += ["  10.0 0.0 0.0", "  0.0 10.0 0.0", "  0.0 0.0 10.0"]
    lines.append(" ".join(elements))
    lines.append(" ".join(str(c) for c in counts))
    lines.append("Direct")
    for i in range(sum(counts)):
        lines.append(f"  0.1 0.2 0.3")
    path.write_text("\n".join(lines) + "\n")


class ChgdiffPotcarOrderTests(unittest.TestCase):
    """POTCAR 段顺序跟随实际写入的 POSCAR，而不是 project.json 声明顺序。"""

    def test_potcar_follows_written_poscar_order(self):
        """CONTCAR 是 Cu-first，project.json 声明 C-first，POTCAR 必须用 Cu-first。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            opt = root / "01_opt" / "run-001"
            (opt / "input").mkdir(parents=True)
            (opt / "output").mkdir(parents=True)

            # 源 POTCAR 是 Cu 在前、C 在后（与 OPT 的 POSCAR 顺序一致）
            _write_potcar(opt / "input" / "POTCAR", ["Cu", "C"])
            # 弛豫后的 CONTCAR 仍是 Cu-first
            _write_poscar(opt / "output" / "CONTCAR", ["Cu", "C"], [1, 72])
            (opt / "output" / "OUTCAR").write_text(
                " NGXF = 216 NGYF = 216 NGZF = 160\n")

            from stages import chgdiff

            project = dict(
                project_id="Cu-demo", system_title="Cu-demo",
                remote_base="/remote", remote_root="/remote/Cu-demo",
                # project.json 声明的顺序与结构实际顺序相反
                elements=["C", "Cu"], element_counts={"C": 72, "Cu": 1},
                substrate_elements=["C"], adsorbate_elements=["Cu"],
                shared_ngxf=216, shared_ngyf=216, shared_ngzf=160,
                encut=480, kpoints={"grid": [3, 3, 1]},
                vdw_settings={"IVDW": 11},
                pbs_resources={"nodes": 1, "ppn": 120, "ncore": 8, "kpar": 1},
                pbs_name_template_chgdiff="CuC72-chgdiff-{component}",
            )
            templates = root / "templates"
            templates.mkdir()
            (templates / "INCAR").write_text("ENCUT = 480\n")
            (templates / "KPOINTS").write_text("k\n")
            (templates / "vdw_kernel.bindat").write_text("kernel")

            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(
                    chgdiff.project_module, "load", return_value=project))
                stack.enter_context(patch.object(
                    chgdiff.project_module, "validate"))
                stack.enter_context(patch.object(
                    chgdiff.project_module, "local_project_root",
                    return_value=root))
                stack.enter_context(patch.object(
                    chgdiff.project_module, "local_opt_input_dir",
                    return_value=opt / "input"))
                stack.enter_context(patch.object(
                    chgdiff.project_module, "local_opt_output_dir",
                    return_value=opt / "output"))
                stack.enter_context(patch.object(
                    chgdiff.project_module, "pbs_name",
                    return_value="CuC72-chgdiff"))
                stack.enter_context(patch.object(
                    chgdiff, "_read_ngxf_from_outcar", return_value=(216, 216, 160)))
                stack.enter_context(patch.object(
                    chgdiff, "_template", side_effect=lambda name: templates / name))
                stack.enter_context(patch.object(
                    chgdiff, "_read_common_pbs", return_value="#PBS -N old"))
                with contextlib.redirect_stdout(io.StringIO()):
                    chgdiff.prepare("Cu-demo", run_id="run-001", standard=True,
                                   opt_run="run-001")

            combined = root / "04_chgdiff" / "combined" / "run-001" / "input"
            poscar_species = structure.load(combined / "POSCAR").elements
            potcar_species = potcar.segment_species(combined / "POTCAR")
            self.assertEqual(poscar_species, ["Cu", "C"])
            self.assertEqual(potcar_species, poscar_species)

            # substrate / adsorbate 各自只有单一元素，顺序天然确定
            for comp, species in (("substrate", ["C"]), ("adsorbate", ["Cu"])):
                folder = root / "04_chgdiff" / comp / "run-001" / "input"
                self.assertEqual(
                    potcar.segment_species(folder / "POTCAR"),
                    structure.load(folder / "POSCAR").elements)
                self.assertEqual(species, potcar.segment_species(folder / "POTCAR"))

    def test_validate_rejects_potcar_order_mismatch(self):
        """POTCAR 顺序与 POSCAR 不一致时，一致性校验必须拒绝而不是放行。"""
        from cli import chgdiff as cli_chgdiff

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = dict(
                project_id="Cu-demo", system_title="Cu-demo",
                remote_base="/remote", remote_root="/remote/Cu-demo",
                elements=["C", "Cu"], element_counts={"C": 72, "Cu": 1},
                substrate_elements=["C"], adsorbate_elements=["Cu"],
                shared_ngxf=216, shared_ngyf=216, shared_ngzf=160,
                encut=480, kpoints={"grid": [3, 3, 1]},
                vdw_settings={"IVDW": 11},
                pbs_resources={"nodes": 1, "ppn": 120, "ncore": 8, "kpar": 1},
                pbs_name_template_chgdiff="CuC72-chgdiff-{component}",
            )

            # combined 的 POSCAR 是 Cu-first，POTCAR 却按 project.json 声明的
            # C-first 排列 —— 这正是修复前 Cu-demo 的真实错配。
            folders = {}
            for comp in ("combined", "substrate", "adsorbate"):
                folder = root / "04_chgdiff" / comp / "run-001"
                (folder / "input").mkdir(parents=True)
                folders[comp] = folder / "input"

            _write_poscar(folders["combined"] / "POSCAR", ["Cu", "C"], [1, 72])
            _write_potcar(folders["combined"] / "POTCAR", ["C", "Cu"])
            _write_poscar(folders["substrate"] / "POSCAR", ["C"], [72])
            _write_potcar(folders["substrate"] / "POTCAR", ["C"])
            _write_poscar(folders["adsorbate"] / "POSCAR", ["Cu"], [1])
            _write_potcar(folders["adsorbate"] / "POTCAR", ["Cu"])

            incar = "ENCUT = 480\nNGXF = 216\nNGYF = 216\nNGZF = 160\n"
            for comp in ("combined", "substrate", "adsorbate"):
                (folders[comp] / "INCAR").write_text(incar)

            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(
                    cli_chgdiff, "load_project", return_value=project))
                stack.enter_context(patch.object(
                    cli_chgdiff, "_component_target_path",
                    side_effect=lambda pid, comp, run_id=None: folders[comp]))
                stack.enter_context(patch.object(
                    cli_chgdiff, "expected_grid", return_value=(216, 216, 160)))
                stream = io.StringIO()
                with contextlib.redirect_stdout(stream):
                    valid = cli_chgdiff.step_validate("Cu-demo", "run-001")
                self.assertFalse(valid)
                self.assertIn("POTCAR 顺序", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
