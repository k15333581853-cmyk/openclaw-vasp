import contextlib,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
from remote import elf_inventory

class ElfInventoryTests(unittest.TestCase):
    def test_skips_incomplete_and_nonconverged_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for number in range(1,5):
                p=root/'04_chgdiff/combined'/f'run-{number:03d}';p.mkdir(parents=True)
                (p/'ELFCAR').write_text('ELF')
                (p/'OUTCAR').write_text('aborting loop because EDIFF is reached\nGeneral timing and accounting')
            (root/'04_chgdiff/combined/run-002/ELFCAR').write_text('')
            (root/'04_chgdiff/combined/run-003/OUTCAR').write_text('General timing and accounting')
            (root/'04_chgdiff/combined/run-004/OUTCAR').write_text('still running')
            (root/'07_elf').mkdir();(root/'07_elf/run-009').write_text('occupied')
            def execute(session,script,marker):
                output=io.StringIO()
                with contextlib.redirect_stdout(output):exec(script,{})
                return json.loads(output.getvalue().split(marker)[1])
            with patch.object(elf_inventory,'run_python',side_effect=execute):result=elf_inventory.scan(None,str(root))
            self.assertEqual(result,{'completed_source_runs':['run-001'],'elf_runs':['run-009']})
