"""Band menu chooses once, never prompts for run numbers or falls back to old runs."""
import contextlib,io,sys,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import run
from cli import band

class BandMenuTests(unittest.TestCase):
    def make_run(self,root,stage,rid,status='prepared'):
        _,p=run.create_run(root,stage,rid)
        run.write_manifest(p,{'run_id':rid,'status':status,'source_static_run':'run-002','job_id':None})
        return p

    def execute(self,root,choices,argv=None,**mocks):
        stack=contextlib.ExitStack();self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys,'argv',argv or ['band.py','Ru','--advanced']))
        stack.enter_context(patch.object(band.project,'local_project_root',return_value=root))
        stack.enter_context(patch.object(band,'show_status'))
        ask=stack.enter_context(patch('builtins.input',side_effect=choices))
        calls={k:stack.enter_context(patch.object(band,k,**v)) for k,v in mocks.items()}
        with contextlib.redirect_stdout(io.StringIO()):result=band.main()
        return result,ask,calls

    def test_prepare_submit_export_cancel_use_one_current_run_without_extra_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);old=self.make_run(root,'band','run-001','completed')
            for rid in ['run-001','run-002']:self.make_run(root,'static',rid,'completed')
            def prepare(project,source,rid=None):
                self.make_run(root,'band','run-002');return {'run_id':'run-002'}
            result,ask,calls=self.execute(root,['1','2','4','5','0'],prepare_inputs={'side_effect':prepare},submit_run={'return_value':True},extract_results={'return_value':True},cancel_run={'return_value':True})
            self.assertEqual(result,0);self.assertEqual(ask.call_count,5)
            calls['prepare_inputs'].assert_called_once_with('Ru',None,None)
            for name in ['submit_run','extract_results','cancel_run']:calls[name].assert_called_once_with('Ru','run-002')
            self.assertEqual(run.read_manifest(old)['status'],'completed')

    def test_failed_prepare_does_not_submit_previous_prepared_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.make_run(root,'band','run-001');self.make_run(root,'static','run-002')
            _,_,calls=self.execute(root,['1','2','0'],prepare_inputs={'return_value':False},submit_run={'return_value':True})
            calls['submit_run'].assert_not_called()

    def test_repeated_cancel_after_delete_never_targets_older_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);old=self.make_run(root,'band','run-001');latest=self.make_run(root,'band','run-002')
            _,_,calls=self.execute(root,['5','5','0'],cancel_run={'side_effect':lambda *a:shutil.rmtree(latest) or True})
            calls['cancel_run'].assert_called_once_with('Ru','run-002');self.assertTrue(old.is_dir())

    def test_completed_latest_run_cannot_be_resubmitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.make_run(root,'band','run-002','completed')
            _,_,calls=self.execute(root,['2','0'],submit_run={'return_value':True})
            calls['submit_run'].assert_not_called()

    def test_short_numbers_in_explicit_options_are_normalized(self):
        self.assertEqual([band.normalize_run(x) for x in ['2','002','run-002']],['run-002']*3)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.make_run(root,'band','run-001')
            _,_,calls=self.execute(root,[],argv=['band.py','Ru','--prepare','--static-run','002','--run','3'],prepare_inputs={'return_value':{'run_id':'run-003'}})
            calls['prepare_inputs'].assert_called_once_with('Ru','run-002','run-003')
