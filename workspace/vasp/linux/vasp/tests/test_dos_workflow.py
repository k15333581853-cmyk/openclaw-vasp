"""Regression checks for spin inputs and interactive VASPKIT extraction."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.incar import enable_collinear_spin, parse, set_parameters
from stages.dos import patch_incar_for_dos
from cli.dos_export import build_input, collect_requests, result_folder_name, reserve_result_folder, export_results
from cli import dos


class DosWorkflowTests(unittest.TestCase):
    def setUp(self):
        # Unit tests exercise renderers locally; separate integration tests use real stdio MCP.
        from postprocess.backends.matplotlib.matplotlib_mcp import native_tool
        context=native_tool('unit-test-renderer')
        context.__enter__();self.addCleanup(context.__exit__,None,None,None)

    def test_orbital_and_element_case_is_normalized(self):
        self.assertEqual(build_input('115',[('PD','D'),('c','P')]),build_input('115',[('Pd','d'),('C','p')]))
        self.assertEqual(result_folder_name('115',[('PD','D'),('c','P')]),'115-selected-orbitals-Pd-d-C-p')
        answers=iter(['115','c','P','PD','D','0'])
        requests=collect_requests(lambda *args:next(answers),lambda _:None)
        self.assertEqual(requests[0][1],[('C','p'),('Pd','d')])

    def test_spin_and_dos_patch_preserve_moments_and_remove_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/'POSCAR').write_text('C Au\n1\n5 0 0\n0 5 0\n0 0 15\nC Au\n1 1\nDirect\n0 0 .5\n.5 .5 .5\n')
            incar = p/'INCAR'
            incar.write_text('ISPIN=1; NEDOS=2001\nISPIN=1\nMAGMOM=0.1 2.0\nLMAXMIX=6\nISMEAR=0 # comment\n')
            enable_collinear_spin(incar, p/'POSCAR')
            patch_incar_for_dos(incar)
            first = incar.read_text()
            enable_collinear_spin(incar, p/'POSCAR')
            patch_incar_for_dos(incar)
            self.assertEqual(first, incar.read_text())
            values = parse(incar)
            self.assertEqual(values['ISPIN'], '2')
            self.assertEqual(values['MAGMOM'], '0.1 2.0')
            self.assertEqual(values['LMAXMIX'], '6')
            self.assertEqual(values['NEDOS'], '2001')
            self.assertEqual(values['ICHARG'], '11')
            self.assertEqual(first.count('ISPIN ='), 1)

    def test_vaspkit_menu_sequences_and_multiple_groups(self):
        self.assertEqual(build_input('114', [('Au', '')]), '11\n114\n1\nAu\n0\n0\n')
        stdin = build_input('115', [('Au', 'd'), ('1-4', 's pz')])
        self.assertEqual(stdin, '11\n115\nAu\nd\n1-4\ns pz\n\n0\n0\n')
        answers = iter(['111 113 114 115', 'Au', 'Au', 'd', 'C', 'p', '0'])
        requests = collect_requests(lambda *args: next(answers), lambda _: None)
        self.assertEqual([r[0] for r in requests], ['111', '113', '114', '115'])
        with self.assertRaises(ValueError):
            build_input('114', [('Au; touch x', '')])

    def test_readable_names_match_both_sides_and_skip_collisions(self):
        self.assertEqual(result_folder_name('111', []), '111-total-DOS')
        self.assertEqual(result_folder_name('113', []), '113-element-PDOS')
        self.assertEqual(result_folder_name('114', [('Ru', '')]), '114-selected-atoms-Ru')
        self.assertEqual(result_folder_name('115', [('Ru', 'd'), ('C', 'p')]), '115-selected-orbitals-Ru-d-C-p')
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            (base/'111-total-DOS').mkdir()
            calls=[]
            def remote(cmd, **kwargs):
                calls.append(cmd)
                if len(calls)==1:
                    return 0, 'FileExistsError: already exists', ''
                return 0, '__RESERVED__', ''
            local, remote_path=reserve_result_folder(base, '/remote/postprocess', '111-total-DOS', remote)
            self.assertEqual(local.name, '111-total-DOS-3')
            self.assertEqual(remote_path.rsplit('/',1)[-1], local.name)
            self.assertFalse((base/'111-total-DOS-2').exists())

    def test_export_routes_data_and_logs_to_separate_run_directories(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'run-001'
            from core import run
            run.write_manifest(root, {'stage':'dos','run_id':'run-001','project_id':'fixture'})
            calls=[]
            def remote(cmd, **kwargs):
                calls.append(cmd)
                if len(calls)==1:
                    return 0, '__RESERVED__', ''
                return 0, '__EXPORT_JSON__'+json.dumps({'ok': True, 'files':['TDOS.dat','vaspkit.log']}), ''
            def download(remote, local):
                local.write_text('The Fermi Energy will be set to zero eV' if local.name == 'vaspkit.log' else '#Energy TDOS\n-1 1\n0 2\n1 1\n')
                return True
            api=SimpleNamespace(ask=lambda *a:'111', _latest_run_id=lambda p:'run-001',
                _read_manifest=lambda p,r:(root/'.run/run.json',{'remote_directory':'/remote/run-001'}),
                run_server_exec=remote, download_file=download, step=lambda *a:None,
                fail=lambda *a:None, warn=lambda *a:None)
            self.assertTrue(export_results('fixture', api))
            self.assertTrue((root/'output/vaspkit/111-total-DOS/TDOS.dat').is_file())
            self.assertEqual(len(list((root/'output/plots/dos').rglob('TDOS-full.png'))), 1)
            self.assertFalse((root/'output/vaspkit/111-total-DOS/vaspkit.log').exists())
            self.assertTrue((root/'.run/logs/vaspkit/111-total-DOS/vaspkit.log').is_file())
            report=json.loads((root/'.run/logs/vaspkit/111-total-DOS/export.json').read_text())
            self.assertEqual(report['remote_directory'].rsplit('/',1)[-1], '111-total-DOS')

    def test_nonspin_scf_blocks_spin_dos_before_upload_or_qsub(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); inp = p/'input'; inp.mkdir()
            for name in ('POSCAR', 'POTCAR', 'KPOINTS', 'runvasp.pbs'):
                (inp/name).write_text('fixture')
            (inp/'INCAR').write_text('ISPIN=2\n')
            data = {'remote_planned':'/remote/dos/run-001', 'source_static_run':'run-001'}
            with patch.object(dos, 'load_project', return_value={'remote_root':'/remote'}), patch.object(dos, '_read_manifest', return_value=(p/'.run/run.json',data)), patch.object(dos, 'run_server_exec', return_value=(0,'__SPIN_SCF_FAIL__','')), patch.object(dos.subprocess,'run') as run:
                self.assertFalse(dos.step_submit('fixture','run-001'))
                run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
