"""ELF reuses one verified source; no VASP submission or unrelated downloads."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[3])]
from core import run
from stages import elf


class ElfWorkflowTests(unittest.TestCase):
    def test_prepare_copies_only_elfcar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);blob=b'ELF fixture';info={'size':len(blob),'sha256':hashlib.sha256(blob).hexdigest()}
            session=Mock();session.download.side_effect=lambda remote,local:local.write_bytes(blob)
            with patch.object(elf.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(elf.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(elf,'scan',return_value={'completed_source_runs':['run-001'],'elf_runs':[]}),patch.object(elf,'_result',side_effect=[info,True]) as execute:
                m=elf.prepare('Ru','run-001')
            self.assertEqual(m['dependencies'],['04_chgdiff/combined/run-001'])
            self.assertEqual(m['status'],'prepared');self.assertIsNone(m['job_id'])
            self.assertEqual(list(m['input_files']),['ELFCAR'])
            session.download.assert_called_once()
            self.assertTrue(session.download.call_args.args[0].endswith('/07_elf/run-001/ELFCAR'))
            self.assertNotIn('qsub',str(execute.call_args_list))
            self.assertEqual([p.name for p in (root/'07_elf/run-001/input').iterdir()],['ELFCAR'])

    def test_missing_source_does_not_allocate_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.object(elf.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(elf.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=Mock()),patch.object(elf,'scan',return_value={'completed_source_runs':['run-001'],'elf_runs':[]}),patch.object(elf,'_result',side_effect=RuntimeError('no ELFCAR')):
                with self.assertRaises(RuntimeError):elf.prepare('Ru','run-001')
            self.assertFalse((root/'07_elf').exists())

    def test_reject_path_input_before_connecting(self):
        with self.assertRaises(ValueError):elf.prepare('Ru','../run-001')

    def test_auto_selects_remote_source_and_numbers_both_sides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'07_elf/run-003').mkdir(parents=True)
            blob=b'ELF';info={'size':len(blob),'sha256':hashlib.sha256(blob).hexdigest()}
            session=Mock();session.download.side_effect=lambda remote,local:local.write_bytes(blob)
            with patch.object(elf.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(elf.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(elf,'scan',return_value={'completed_source_runs':['run-001','run-002'],'elf_runs':['run-007']}),patch.object(elf,'_result',side_effect=[info,True]):
                m=elf.prepare('Ru')
            self.assertEqual(m['source_chgdiff_run'],'run-002')
            self.assertEqual(m['run_id'],'run-008')
            self.assertEqual(sorted(p.name for p in (root/'07_elf/run-008').iterdir()),['.run','input','output'])
