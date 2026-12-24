"""Current runs keep management files hidden and retain their identity."""
import json,sys,tempfile,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import run

class HiddenMetadataTests(unittest.TestCase):
    def test_create_run_exposes_only_inputs_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            _,folder=run.create_run(Path(tmp),'opt')
            run.write_manifest(folder,{'job_id':'123.sample01'})
            self.assertEqual(sorted(x.name for x in folder.iterdir() if not x.name.startswith('.')),['input','output'])
            self.assertEqual(run.read_manifest(folder)['job_id'],'123.sample01')
            self.assertEqual(run.manifest_root(run.manifest_path(folder)),folder)
            self.assertTrue(run.log_dir(folder).is_dir())

