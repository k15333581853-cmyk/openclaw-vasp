"""Project shorthand must resolve to source CIF, never a nonexistent root/Pd."""
import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
from cli import vasp_go

class OptSourceTests(unittest.TestCase):
    def test_project_shorthand_uses_recorded_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'Pd';(root/'00_source').mkdir(parents=True)
            source=root/'00_source/Pd.cif';source.write_text('fixture')
            with patch('core.project.local_project_root',return_value=root),patch('core.project.load',return_value={'source_cif':'00_source/Pd.cif'}):
                self.assertEqual(vasp_go.resolve_source_cif('Pd','Pd'),source)
                with patch.object(sys,'argv',['vasp_go','Pd']),patch('cli.workflow_menu.menu',return_value=0) as menu:
                    self.assertEqual(vasp_go.main(),0)
                    self.assertEqual(menu.call_args.args[3]['cif'],str(source))

    def test_explicit_path_and_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'model.cif';source.write_text('fixture')
            self.assertEqual(vasp_go.resolve_source_cif(str(source),'Pd'),source)
            with self.assertRaisesRegex(FileNotFoundError,'找不到源 CIF'):
                vasp_go.resolve_source_cif(str(Path(tmp)/'missing.cif'),'Pd')

    def test_project_source_cannot_escape_source_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);other=root/'other.cif';other.write_text('fixture')
            with patch('core.project.local_project_root',return_value=root),patch('core.project.load',return_value={'source_cif':'other.cif'}):
                with self.assertRaises(FileNotFoundError):vasp_go.resolve_source_cif('Pd','Pd')
