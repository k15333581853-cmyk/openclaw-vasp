"""Continuation preserves physics and history; remote operations are mocked."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack

from ase import Atoms
from ase.io import write
from core import run
from stages import opt_continue as opt
from remote import workflow_runner as runner


class OptContinuationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        _, self.source = run.create_run(self.root, 'opt', 'run-001')
        atoms = Atoms('C', positions=[[0, 0, 0]], cell=[5, 5, 5], pbc=True)
        write(self.source/'input/POSCAR', atoms, format='vasp')
        atoms.positions[0, 0] = .2
        write(self.source/'output/CONTCAR', atoms, format='vasp')
        (self.source/'output/OUTCAR').write_text('General timing and accounting')
        for name, text in {'INCAR':'ENCUT=480\nEDIFFG=-0.01\nKPAR=4\n',
                           'KPOINTS':'original mesh', 'POTCAR':'original potential',
                           'runvasp.pbs':'#PBS -N old\n#PBS -o batch.out\n#PBS -e batch.err\nmpirun vasp\n'}.items():
            (self.source/'input'/name).write_text(text)
        self.snapshot = dict(active=False, normal_end=True, converged=False, fatal=False)
        self.hashes = {p.name: run.sha256(p) for sub in ('input','output') for p in (self.source/sub).iterdir()}
        stack = self.enterContext(ExitStack())
        stack.enter_context(patch.object(opt.project, 'local_project_root', return_value=self.root))
        stack.enter_context(patch.object(opt.project, 'load', return_value={'remote_root':'/remote/Pd'}))
        stack.enter_context(patch.object(opt.jobs, 'inspect', side_effect=lambda *a:self.snapshot))
        stack.enter_context(patch.object(opt.jobs, 'remote_call', side_effect=lambda *a:self.hashes))
        stack.enter_context(patch.object(opt.jobs, 'collect'))

    def test_inherits_exact_inputs_and_uses_final_structure(self):
        before = {str(p):run.sha256(p) for p in self.source.rglob('*') if p.is_file()}
        result = opt.prepare('Pd', 'run-001', 'run-002')
        target = self.root/'01_opt/run-002'
        for name in ('INCAR','KPOINTS','POTCAR'):
            self.assertEqual(run.sha256(target/'input'/name), self.hashes[name])
        self.assertEqual(run.sha256(target/'input/POSCAR'), self.hashes['CONTCAR'])
        self.assertEqual(sorted(p.name for p in target.iterdir()), ['.run','input','output'])
        self.assertEqual(result['continuation']['parameter_changes'], {})
        self.assertEqual(result['dependencies'], ['01_opt/run-001'])
        self.assertIn('.run/logs/batch.o', (target/'input/runvasp.pbs').read_text())
        for path, digest in before.items():self.assertEqual(run.sha256(Path(path)), digest)
        with self.assertRaises(FileExistsError):opt.prepare('Pd','run-001','run-002')

    def test_edited_input_refused_without_creating_target(self):
        (self.source/'input/INCAR').write_text('KPAR=1')
        with self.assertRaisesRegex(ValueError,'历史实际运行不一致'):
            opt.prepare('Pd','run-001','run-002')
        self.assertFalse((self.root/'01_opt/run-002').exists())

    def test_active_fatal_abnormal_and_converged_sources_refused(self):
        for field, value in [('active',True),('fatal',True),('normal_end',False),('converged',True)]:
            with self.subTest(field=field):
                original = self.snapshot.copy();self.snapshot[field] = value
                with self.assertRaises(ValueError):opt.prepare('Pd','run-001','run-002')
                self.snapshot = original
        self.assertFalse((self.root/'01_opt/run-002').exists())

    def test_dispatch_bypasses_cif_preparation(self):
        with patch.object(runner,'next_id',return_value='run-002'),patch.object(opt,'prepare',return_value={'run_id':'run-002'}) as prepare:
            self.assertEqual(runner.prepare('Pd','opt',{'continue_from':'run-001'}),'run-002')
            prepare.assert_called_once_with('Pd','run-001','run-002')

    def test_menu_seven_pins_selected_source(self):
        from cli import workflow_menu as menu
        with patch('builtins.input',side_effect=['7','1','0']),patch.object(runner,'start') as start:
            menu.menu('Pd','opt',lambda:None,{'cif':'must-not-be-used.cif','fix_incar':True})
            start.assert_called_once_with('Pd','opt',{'continue_from':'run-001'})

    def test_worker_accepts_unconverged_continuation_source(self):
        opt.prepare('Pd','run-001','run-002')
        target = self.root/'01_opt/run-002'
        from core import workflow
        workflow.create(target,'Pd','opt',{'continue_from':'run-001'})
        steps = runner.actions(target)
        self.assertEqual(steps[0][0],'validate_source')
        self.assertEqual(steps[0][1]({})['dependencies'],['01_opt/run-001'])


if __name__ == '__main__':unittest.main()
