"""The pipeline pins exact dependencies, waits before advancing, and stops on failure."""
import sys,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch,Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import cohp,run
from remote import cohp_pipeline as pipeline

class CohpPipelineTests(unittest.TestCase):
    def exercise(self,failed=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);events=[]
            def create(component,rid,**fields):
                _,folder=cohp.create_run(root,component,rid)
                m=dict(run_id=rid,remote_directory='/remote/'+component+'/'+rid,job_id='123',**fields)
                run.write_manifest(folder,m);return m
            create('singlepoint','run-003')
            def inspect(remote,job,lobster):
                events.append(('wait',remote))
                return dict(finished=True,converged=not failed,error=False,qstat_rc=1,tail='fixture')
            def second(project,source,run_id=None):
                events.append(('prepare_second',source));return create('second','run-007',source_singlepoint_run=source,vasp_job_id='123')
            def third(project,source,pairs,emin,emax,run_id=None):
                events.append(('prepare_lobster',source));return create('cohp','run-009',source_second_run=source,lobster_job_id='123')
            with patch.object(sys,'argv',['pipeline','Ru','--first-run','run-003','--pairs','73-1']),patch.object(pipeline.project,'local_project_root',return_value=root),patch.object(pipeline,'inspect',side_effect=inspect),patch.object(pipeline,'JumpSession',return_value=Mock()),patch.object(pipeline,'load_config',return_value={}),patch.object(pipeline,'prepare_cohp',side_effect=second),patch.object(pipeline,'prepare_lobster',side_effect=third),patch('postprocess.extractors.cohp.extract',return_value={}) as extract:
                if failed:
                    with self.assertRaisesRegex(RuntimeError,'未达到 EDIFF'):pipeline.main()
                    extract.assert_not_called()
                else:pipeline.main();extract.assert_called_once_with('Ru','run-009')
            progress=json.loads((run.log_dir(cohp.run_path(root,'singlepoint','run-003'))/'pipeline/progress.json').read_text())
            self.assertEqual(progress['stage'],'failed' if failed else 'completed')
            return events
    def test_automatic_sequence_pins_each_generated_run(self):
        self.assertEqual(self.exercise(),[('wait','/remote/singlepoint/run-003'),('prepare_second','run-003'),('wait','/remote/second/run-007'),('prepare_lobster','run-007'),('wait','/remote/cohp/run-009')])
    def test_failed_first_calculation_stops_before_second(self):
        self.assertEqual(self.exercise(True),[('wait','/remote/singlepoint/run-003')])
